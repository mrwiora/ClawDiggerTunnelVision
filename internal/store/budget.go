package store

// @relation(REV-013, REV-902, scope=file)

import (
	"context"
	"database/sql"
	"errors"
	"fmt"
	"time"

	"github.com/the78mole/ClawDiggerTunnelVision/internal/money"
)

// Money in millionths of a dollar.
type Money = money.Money

// Dollar is one dollar.
const Dollar = money.Dollar

// Limit for one window. Nothing may exceed a hard one. A soft one only holds up new reviews.
type Limit struct {
	Amount Money
	Hard   bool
}

// Limits for the cost of reviews.
type Limits struct {
	FiveHours, Week, Month Limit
	MonthStartsOn          int // day of the month from 1 to 28, in UTC
	Also                   []Budget
}

// Budget per month that holds besides the limits of the server, for the jobs of one repository or of one payer. Other
// jobs are not affected, so callers can always give all budgets.
type Budget struct {
	Name string // for people
	Limit
	MonthStartsOn int
	Repository    int64  // 0: of all
	Payer         string // empty: of all
}

// Window of a limit.
type Window struct {
	Name string
	Limit
	Used   Money
	Resets time.Time // zero: nothing was spent, it has not begun
	scope  Budget    // whose cost counts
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
	for _, one := range append([]Budget{{Name: "month", Limit: limits.Month, MonthStartsOn: limits.MonthStartsOn}}, limits.Also...) {
		begin := monthBegan(one.MonthStartsOn, now)
		window := Window{Name: one.Name, Limit: one.Limit, Resets: begin.AddDate(0, 1, 0), scope: one}
		query := "SELECT COALESCE(SUM(cost), 0) FROM spending WHERE at >= ?1"
		if one.Repository != 0 || one.Payer != "" {
			query = "SELECT COALESCE(SUM(cost), 0) FROM jobs JOIN spending ON job = jobs.id WHERE at >= ?1 AND " + inScope
		}
		if err := db.QueryRowContext(ctx, query, millis(begin), one.Repository, one.Payer).Scan(&window.Used); err != nil {
			return nil, err
		}
		found = append(found, window)
	}
	return found, nil
}

func (b Budget) covers(order Order) bool {
	return (b.Repository == 0 || b.Repository == order.Repository) && (b.Payer == "" || b.Payer == order.Payer)
}

// windowsFor are those that hold for a job.
func windowsFor(ctx context.Context, db querier, limits Limits, order Order, now time.Time) ([]Window, error) {
	all := limits.Also
	limits.Also = nil
	for _, budget := range all {
		if budget.covers(order) {
			limits.Also = append(limits.Also, budget)
		}
	}
	return windows(ctx, db, limits, now)
}

// inScope chooses the jobs that a budget is for, with the repository as the second value and the payer as the third one.
const inScope = "(?2 = 0 OR repository = ?2) AND (?3 = '' OR payer = ?3)"

// checked fits needed into the windows. For each of them, others gives a query for what is reserved by others within its
// scope, with job as the first value.
func checked(ctx context.Context, db querier, state []Window, needed Money, job int64, others string, beyond bool, now time.Time,
	more ...any) (Verdict, error) {
	held := make([]Money, len(state))
	for i, window := range state {
		if others == "" {
			break
		}
		values := append([]any{job, window.scope.Repository, window.scope.Payer}, more...)
		if err := db.QueryRowContext(ctx, others, values...).Scan(&held[i]); err != nil {
			return Verdict{}, err
		}
	}
	return decide(state, needed, held, beyond, now), nil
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
		var before, paid Money
		var order Order
		err := tx.QueryRowContext(ctx, "SELECT repository, payer, force, estimate, (SELECT COALESCE(SUM(cost), 0) FROM spending WHERE job = jobs.id) "+
			"FROM jobs WHERE id = ? AND lease = ? AND state = 'running'", lease.Job, lease.number).Scan(&order.Repository, &order.Payer, &force, &before, &paid)
		if errors.Is(err, sql.ErrNoRows) {
			return ErrLeaseLost
		} else if err != nil {
			return err
		}
		state, err := windowsFor(ctx, tx, limits, order, now)
		if err != nil {
			return err
		}
		needed, others := estimate, "SELECT COALESCE(SUM(MAX(0, estimate - (SELECT COALESCE(SUM(cost), 0) FROM spending "+
			"WHERE job = jobs.id))), 0) FROM jobs WHERE id <> ?1 AND estimate > 0 AND state IN ('waiting', 'running') AND "+inScope
		begun := before > 0
		if begun {
			needed, others = max(0, estimate-paid), ""
		}
		verdict, err = checked(ctx, tx, state, needed, lease.Job, others, begun || force, now)
		if err != nil || !verdict.Start {
			return err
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
		var order Order
		err := tx.QueryRowContext(ctx, "SELECT repository, payer FROM jobs WHERE id = ? AND lease = ? AND state = 'running'",
			lease.Job, lease.number).Scan(&order.Repository, &order.Payer)
		if errors.Is(err, sql.ErrNoRows) {
			return ErrLeaseLost
		} else if err != nil {
			return err
		}
		state, err := windowsFor(ctx, tx, limits, order, now)
		if err != nil {
			return err
		}
		verdict, err = checked(ctx, tx, state, most, lease.Job, "SELECT COALESCE(SUM(most), 0) FROM requests JOIN jobs ON jobs.id = job "+
			"WHERE NOT (job = ?1 AND requests.lease = ?4) AND at > ?5 AND "+inScope, true, now,
			lease.number, millis(now.Add(-RequestLife)))
		if err != nil || !verdict.Start {
			return err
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

// decide whether needed fits next to what others have reserved but not spent, in every window. beyond: soft limits do not
// count.
func decide(state []Window, needed Money, others []Money, beyond bool, now time.Time) Verdict {
	verdict := Verdict{Start: true}
	for i, window := range state {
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
		case needed > left-others[i]:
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
		if err := spend(ctx, tx, lease.Job, model, cost, now); err != nil {
			return err
		}
		_, err := tx.ExecContext(ctx, "DELETE FROM requests WHERE job = ? AND lease = ?", lease.Job, lease.number)
		return err
	})
}

func spend(ctx context.Context, tx *sql.Tx, job int64, model string, cost Money, now time.Time) error {
	if _, err := tx.ExecContext(ctx, "INSERT INTO spending (at, job, model, cost) VALUES (?, ?, ?, ?)", millis(now), job, model, cost); err != nil {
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
	return nil
}

// Batch that was taken back, and whose cost is not known yet.
type Batch struct {
	ID    string
	Job   int64
	Model string
}

// TakeBack notes a batch before it is cancelled.
func (s *Store) TakeBack(ctx context.Context, batch Batch) error {
	_, err := s.db.ExecContext(ctx, "INSERT INTO taken_back (batch, job, model) VALUES (?, ?, ?) ON CONFLICT DO NOTHING", batch.ID, batch.Job, batch.Model)
	return err
}

// TakenBack gives the batches that Settle has not seen.
func (s *Store) TakenBack(ctx context.Context) (found []Batch, err error) {
	rows, err := s.db.QueryContext(ctx, "SELECT batch, job, model FROM taken_back ORDER BY batch")
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	for rows.Next() {
		var one Batch
		if err := rows.Scan(&one.ID, &one.Job, &one.Model); err != nil {
			return nil, err
		}
		found = append(found, one)
	}
	return found, rows.Err()
}

// Settle records what a batch that was taken back has cost, and forgets it. Twice has the effect of once.
func (s *Store) Settle(ctx context.Context, batch Batch, cost Money, now time.Time) error {
	if cost < 0 {
		return errors.New("the cost is negative")
	}
	return s.write(ctx, func(ctx context.Context, tx *sql.Tx) error {
		result, err := tx.ExecContext(ctx, "DELETE FROM taken_back WHERE batch = ?", batch.ID)
		if err := changed(result, err, ErrUnknown); errors.Is(err, ErrUnknown) || cost == 0 {
			return nil
		} else if err != nil {
			return err
		}
		return spend(ctx, tx, batch.Job, batch.Model, cost, now)
	})
}

// Cost of a job so far.
func (s *Store) Cost(ctx context.Context, job int64) (cost Money, err error) {
	err = s.db.QueryRowContext(ctx, "SELECT COALESCE(SUM(cost), 0) FROM spending WHERE job = ?", job).Scan(&cost)
	return cost, err
}
