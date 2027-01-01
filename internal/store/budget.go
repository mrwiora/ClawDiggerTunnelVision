package store

import (
	"context"
	"database/sql"
	"errors"
	"fmt"
	"time"
)

// Money in millionths of a dollar. Sums of it are exact.
type Money int64

// Dollar is one dollar.
const Dollar Money = 1_000_000

func (m Money) String() string { return fmt.Sprintf("%.2f $", float64(m)/float64(Dollar)) }

// Limit for one window. Nothing may exceed a hard one. A soft one only holds up new reviews.
type Limit struct {
	Amount Money
	Hard   bool
}

// Limits for the cost of reviews.
type Limits struct {
	FiveHours, Week, Month Limit
	MonthStartsOn          int // day of the month from 1 to 28, in UTC
}

// Window of a limit.
type Window struct {
	Name string
	Limit
	Used   Money
	Resets time.Time // zero: nothing was spent, it has not begun
}

// Verdict about more cost. Without Start, Ready says when it may be possible, and is zero if it never is.
type Verdict struct {
	Start  bool
	Ready  time.Time
	Reason string
	Hard   bool // no command helps
}

// The windows that begin with a request, by their names in the database.
var rolling = []struct {
	name   string
	length time.Duration
	limit  func(Limits) Limit
}{
	{"5 hours", 5 * time.Hour, func(l Limits) Limit { return l.FiveHours }},
	{"week", 7 * 24 * time.Hour, func(l Limits) Limit { return l.Week }},
}

// RequestLife is how long a request without an answer still counts. A worker has to give up its requests before that.
const RequestLife = 15 * time.Minute

// Poll is how long to wait if only the reviews of others hold up a job, since nobody knows what they will really cost.
const Poll = 10 * time.Minute

// querier is a transaction or the database.
type querier interface {
	QueryRowContext(ctx context.Context, query string, args ...any) *sql.Row
}

// Windows as they are now.
func (s *Store) Windows(ctx context.Context, limits Limits, now time.Time) ([]Window, error) {
	return windows(ctx, s.db, limits, now)
}

func windows(ctx context.Context, db querier, limits Limits, now time.Time) ([]Window, error) {
	found := []Window{}
	for _, one := range rolling {
		window := Window{Name: one.name, Limit: one.limit(limits)}
		var began int64
		var used Money
		err := db.QueryRowContext(ctx, "SELECT began, used FROM windows WHERE name = ?", window.Name).Scan(&began, &used)
		if err != nil && !errors.Is(err, sql.ErrNoRows) {
			return nil, err
		}
		if end := time.UnixMilli(began).Add(one.length); err == nil && now.Before(end) {
			window.Used, window.Resets = used, end
		}
		found = append(found, window)
	}
	begin := monthBegan(limits.MonthStartsOn, now)
	month := Window{Name: "month", Limit: limits.Month, Resets: begin.AddDate(0, 1, 0)}
	err := db.QueryRowContext(ctx, "SELECT COALESCE(SUM(cost), 0) FROM spending WHERE at >= ?", millis(begin)).Scan(&month.Used)
	return append(found, month), err
}

func monthBegan(day int, now time.Time) time.Time {
	now = now.UTC()
	begin := time.Date(now.Year(), now.Month(), day, 0, 0, 0, 0, time.UTC)
	if begin.After(now) {
		begin = begin.AddDate(0, -1, 0)
	}
	return begin
}

// Begin reserves the estimate of a review, if it fits into the limits together with what the other reviews that have
// begun will probably still cost. A review that somebody forces only meets hard limits. The same holds for one that has
// begun already, and it does not wait for the others: otherwise two that have paused could hold up each other. Request
// still keeps all of them within the hard limits.
func (s *Store) Begin(ctx context.Context, lease Lease, estimate Money, limits Limits, now time.Time) (Verdict, error) {
	if estimate < 0 {
		return Verdict{}, errors.New("the estimate is negative")
	}
	var verdict Verdict
	err := s.write(ctx, func(ctx context.Context, tx *sql.Tx) error {
		var force bool
		var before, paid, others Money
		err := tx.QueryRowContext(ctx, `
SELECT force, estimate, (SELECT COALESCE(SUM(cost), 0) FROM spending WHERE job = jobs.id),
    (SELECT COALESCE(SUM(MAX(0, other.estimate - (SELECT COALESCE(SUM(cost), 0) FROM spending WHERE job = other.id))), 0)
     FROM jobs AS other WHERE other.id != jobs.id AND other.estimate > 0 AND other.state IN ('waiting', 'running'))
FROM jobs WHERE id = ? AND lease = ? AND state = 'running'`, lease.Job, lease.number).Scan(&force, &before, &paid, &others)
		if errors.Is(err, sql.ErrNoRows) {
			return ErrLeaseLost
		} else if err != nil {
			return err
		}
		state, err := windows(ctx, tx, limits, now)
		if err != nil {
			return err
		}
		begun := before > 0
		needed := estimate
		if begun {
			needed, others = max(0, estimate-paid), 0
		}
		if verdict = decide(state, needed, others, begun || force, now); !verdict.Start {
			return nil
		}
		// At least 1, because 0 means that it has not begun.
		_, err = tx.ExecContext(ctx, "UPDATE jobs SET estimate = ? WHERE id = ?", max(1, estimate), lease.Job)
		return err
	})
	return verdict, err
}

// Request reserves what one request to the model costs at most, if all hard limits have room for it. Spend ends the
// reservation. So workers that ask at the same time cannot exceed a hard limit together.
func (s *Store) Request(ctx context.Context, lease Lease, most Money, limits Limits, now time.Time) (Verdict, error) {
	if most <= 0 {
		return Verdict{}, errors.New("a request costs something")
	}
	var verdict Verdict
	err := s.write(ctx, func(ctx context.Context, tx *sql.Tx) error {
		var held bool
		var others Money
		if err := tx.QueryRowContext(ctx, "SELECT EXISTS (SELECT 1 FROM jobs WHERE id = ?1 AND lease = ?2 AND state = 'running'), "+
			"(SELECT COALESCE(SUM(most), 0) FROM requests WHERE at > ?3 AND NOT (job = ?1 AND lease = ?2))",
			lease.Job, lease.number, millis(now.Add(-RequestLife))).Scan(&held, &others); err != nil {
			return err
		} else if !held {
			return ErrLeaseLost
		}
		state, err := windows(ctx, tx, limits, now)
		if err != nil {
			return err
		}
		if verdict = decide(state, most, others, true, now); !verdict.Start {
			return nil
		}
		if _, err := tx.ExecContext(ctx, "DELETE FROM requests WHERE at <= ?", millis(now.Add(-RequestLife))); err != nil {
			return err
		}
		_, err = tx.ExecContext(ctx, "INSERT INTO requests (job, lease, at, most) VALUES (?, ?, ?, ?) "+
			"ON CONFLICT DO UPDATE SET at = excluded.at, most = excluded.most", lease.Job, lease.number, millis(now), most)
		return err
	})
	return verdict, err
}

// decide whether needed fits next to others, which is reserved but not spent. beyond: soft limits do not count.
func decide(state []Window, needed, others Money, beyond bool, now time.Time) Verdict {
	verdict := Verdict{Start: true}
	for _, window := range state {
		if beyond && !window.Hard || needed == 0 {
			continue
		}
		left := window.Amount - window.Used
		switch {
		case needed > window.Amount:
			return Verdict{Hard: window.Hard, Reason: fmt.Sprintf("%s are needed, and the whole limit is %s (%s)", needed, window.Amount, window.Name)}
		case needed > left:
			if verdict.Start || window.Resets.After(verdict.Ready) {
				verdict.Ready = window.Resets
				verdict.Reason = fmt.Sprintf("%s are needed, and %s are left (%s)", needed, max(0, left), window.Name)
			}
		case needed > left-others:
			if ready := now.Add(Poll); verdict.Start || ready.After(verdict.Ready) {
				verdict.Ready = ready
				verdict.Reason = fmt.Sprintf("other reviews may need the rest of a limit (%s)", window.Name)
			}
		default:
			continue
		}
		verdict.Start = false
		verdict.Hard = verdict.Hard || window.Hard
	}
	return verdict
}

// Spend records what a request has cost, 0 if it has failed. It also counts if the worker has lost its job, because it is paid anyway.
func (s *Store) Spend(ctx context.Context, lease Lease, model string, cost Money, now time.Time) error {
	if cost < 0 {
		return errors.New("the cost is negative")
	}
	return s.write(ctx, func(ctx context.Context, tx *sql.Tx) error {
		if _, err := tx.ExecContext(ctx, "INSERT INTO spending (at, job, model, cost) VALUES (?, ?, ?, ?)",
			millis(now), lease.Job, model, cost); err != nil {
			return err
		}
		for _, window := range rolling {
			if _, err := tx.ExecContext(ctx, `
INSERT INTO windows (name, began, used) VALUES (?1, ?2, ?3) ON CONFLICT (name) DO UPDATE SET
    used = CASE WHEN ?2 >= began + ?4 THEN ?3 ELSE used + ?3 END,
    began = CASE WHEN ?2 >= began + ?4 THEN ?2 ELSE began END`,
				window.name, millis(now), cost, window.length.Milliseconds()); err != nil {
				return err
			}
		}
		_, err := tx.ExecContext(ctx, "DELETE FROM requests WHERE job = ? AND lease = ?", lease.Job, lease.number)
		return err
	})
}

// Cost of a job so far.
func (s *Store) Cost(ctx context.Context, job int64) (cost Money, err error) {
	err = s.db.QueryRowContext(ctx, "SELECT COALESCE(SUM(cost), 0) FROM spending WHERE job = ?", job).Scan(&cost)
	return cost, err
}
