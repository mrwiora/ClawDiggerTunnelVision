package store

// @relation(REV-022, scope=file)

import (
	"context"
	"database/sql"
	"errors"
	"fmt"
	"time"
)

// MaxCrashes is how often a worker may disappear with the same job. After that, the job counts as the reason.
const MaxCrashes = 3

// begun: answers of the model are paid already.
const begun = "EXISTS (SELECT 1 FROM answers WHERE job = jobs.id)"

const nextInQueue = "(SELECT COALESCE(MAX(queued), 0) + 1 FROM jobs)"

// Order is a wish for a review.
type Order struct {
	Repository int64
	Number     int // of the pull request, 0: the whole repository
	Head       string
	Target     string // newest commit of the target branch
	Title      string
	Body       string
	Group      string // of the author, which decides about batches
	Comment    int64  // the one with the command, 0: there is none
	Requested  bool   // by a person
	Force      bool   // also beyond soft limits
	Deep       bool
	Payer      string    // whose own budget pays, see Budget
	Ready      time.Time // not before
	Skip       string    // why there is no review, empty: it waits for one
}

// Lease is the right to work on a job. It ends without signs of life, and then somebody else can have the job.
type Lease struct {
	Job    int64
	number int64
}

// Job that a worker has taken.
type Job struct {
	Lease
	Order
	Created time.Time
	Crashes int
}

// Add puts a review into the queue. It replaces those of the same pull request that wait. isNew is false if this commit
// has a job already and nobody has asked for another one. If that one was only replaced by a push that is gone again, it
// waits once more.
//
// An order with Skip only records why there is no review. It replaces none that has begun.
func (s *Store) Add(ctx context.Context, order Order, now time.Time) (id int64, isNew bool, err error) {
	if order.Head == "" || order.Number < 0 {
		return 0, false, errors.New("no commit or no pull request")
	}
	err = s.write(ctx, func(ctx context.Context, tx *sql.Tx) error {
		if !order.Requested {
			known := false
			if id, known, err = jobFor(ctx, tx, order.Repository, order.Number, order.Head); known || err != nil {
				return err
			}
		}
		state := "waiting"
		if order.Skip != "" {
			state = "skipped"
		}
		if _, err := tx.ExecContext(ctx, "UPDATE jobs SET state = 'superseded', reason = 'a newer job replaced it', estimate = 0 "+
			"WHERE repository = ?1 AND number = ?2 AND state = 'waiting' AND (?3 = 'waiting' OR NOT "+begun+")",
			order.Repository, order.Number, state); err != nil {
			return err
		}
		isNew = true
		if id != 0 {
			_, err := tx.ExecContext(ctx, "UPDATE jobs SET state = ?, reason = ?, crashes = 0, queued = "+nextInQueue+", ready = ?, "+
				"target = ?, title = ?, body = ?, author_group = ? WHERE id = ?", state, order.Skip, millis(order.Ready), order.Target,
				order.Title, order.Body, order.Group, id)
			return err
		}
		return insert(ctx, tx, order, state, order.Skip, now).Scan(&id)
	})
	return id, isNew, err
}

// jobFor an automatic review of this commit. known: it has one that counts. Otherwise id is the automatic one that can be
// used again, 0: there is none. What a person had ordered is never used again, because that wish was replaced.
func jobFor(ctx context.Context, db querier, repository int64, number int, head string) (id int64, known bool, err error) {
	var state string
	err = db.QueryRowContext(ctx, "SELECT id, state FROM jobs WHERE repository = ? AND number = ? AND head = ? ORDER BY queued DESC LIMIT 1",
		repository, number, head).Scan(&id, &state)
	if errors.Is(err, sql.ErrNoRows) {
		return 0, false, nil
	} else if err != nil || state != "superseded" {
		return id, true, err
	}
	// There can only be one automatic job for a commit.
	err = db.QueryRowContext(ctx, "SELECT id, state FROM jobs WHERE repository = ? AND number = ? AND head = ? AND requested = 0",
		repository, number, head).Scan(&id, &state)
	if errors.Is(err, sql.ErrNoRows) {
		return 0, false, nil
	}
	return id, err == nil && state != "superseded" && state != "skipped" && state != "before", err
}

// Reviewed says whether this commit, the newest one of the pull request, has a job that counts. Then automatic jobs that
// wait for another commit have nothing to do any more: their push was taken back.
func (s *Store) Reviewed(ctx context.Context, repository int64, number int, head string) (known bool, err error) {
	err = s.write(ctx, func(ctx context.Context, tx *sql.Tx) error {
		if _, known, err = jobFor(ctx, tx, repository, number, head); !known || err != nil {
			return err
		}
		_, err := tx.ExecContext(ctx, "UPDATE jobs SET state = 'superseded', reason = 'the push was taken back' WHERE repository = ? "+
			"AND number = ? AND head <> ? AND state = 'waiting' AND NOT requested AND NOT "+begun, repository, number, head)
		return err
	})
	return known && err == nil, err
}

func insert(ctx context.Context, tx *sql.Tx, order Order, state, reason string, now time.Time) *sql.Row {
	return tx.QueryRowContext(ctx, "INSERT INTO jobs (repository, number, head, target, title, body, author_group, comment, requested, "+
		"force, deep, payer, state, reason, queued, created, ready) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, "+nextInQueue+", ?, ?) "+
		"RETURNING id", order.Repository, order.Number, order.Head, order.Target, order.Title, order.Body, order.Group, order.Comment,
		order.Requested, order.Force, order.Deep, order.Payer, state, reason, millis(now), millis(order.Ready))
}

// Claim gives the next job that is ready, or nil. Whole repositories come after pull requests, and two workers never
// work on the same pull request. A job whose worker gives no sign of life any more is given again.
func (s *Store) Claim(ctx context.Context, now time.Time, lease time.Duration) (*Job, error) {
	var found *Job
	err := s.write(ctx, func(ctx context.Context, tx *sql.Tx) error {
		at := millis(now)
		if _, err := tx.ExecContext(ctx, "UPDATE jobs SET state = 'failed', estimate = 0, lease = lease + 1, "+
			"reason = 'the worker disappeared several times' WHERE state = 'running' AND lease_until <= ? AND crashes >= ?",
			at, MaxCrashes-1); err != nil {
			return err
		}
		job := &Job{}
		var created, ready int64
		err := tx.QueryRowContext(ctx, `
UPDATE jobs SET crashes = crashes + (state = 'running'), state = 'running', lease = lease + 1, lease_until = ?
WHERE id = (
    SELECT id FROM jobs AS next WHERE (state = 'waiting' AND ready <= ? OR state = 'running' AND lease_until <= ?)
    AND NOT EXISTS (SELECT 1 FROM jobs AS other WHERE other.repository = next.repository AND other.number = next.number
        AND other.id != next.id AND other.state = 'running' AND other.lease_until > ?)
    ORDER BY force DESC, number = 0, queued LIMIT 1)
RETURNING id, lease, repository, number, head, target, title, body, author_group, comment, requested, force, deep, payer,
    created, ready, crashes`,
			millis(now.Add(lease)), at, at, at).Scan(&job.Job, &job.number, &job.Repository, &job.Number, &job.Head, &job.Target,
			&job.Title, &job.Body, &job.Group, &job.Comment, &job.Requested, &job.Force, &job.Deep, &job.Payer, &created, &ready, &job.Crashes)
		if errors.Is(err, sql.ErrNoRows) {
			return nil
		}
		if err != nil {
			return err
		}
		job.Created, job.Ready = time.UnixMilli(created), time.UnixMilli(ready)
		found = job
		// An earlier worker of this pull request gave no sign of life. If it was only slow, it has to stop now.
		_, err = tx.ExecContext(ctx, "UPDATE jobs SET lease = lease + 1, crashes = crashes + 1, (state, reason, estimate) = "+
			"(SELECT IIF(older, 'superseded', 'waiting'), IIF(older, 'a newer job replaced it', ''), IIF(older, 0, jobs.estimate) "+
			"FROM (SELECT jobs.queued < (SELECT queued FROM jobs WHERE id = ?1) AS older)) "+
			"WHERE repository = ?2 AND number = ?3 AND id <> ?1 AND state = 'running'", job.Job, job.Repository, job.Number)
		return err
	})
	if err != nil {
		return nil, err
	}
	return found, nil
}

// Alive is the sign of life of a worker.
func (s *Store) Alive(ctx context.Context, lease Lease, now time.Time, longer time.Duration) error {
	return s.held(ctx, lease, "lease_until = ?", millis(now.Add(longer)))
}

// Postpone gives the job back. It goes on with the answers so far, except if a newer job has come in the meantime.
func (s *Store) Postpone(ctx context.Context, lease Lease, ready time.Time, reason string) error {
	return s.held(ctx, lease, "crashes = 0, ready = ?, (state, reason, estimate) = (SELECT IIF(newer, 'superseded', 'waiting'), "+
		"IIF(newer, 'a newer job replaced it', ?), IIF(newer, 0, jobs.estimate) FROM (SELECT EXISTS (SELECT 1 FROM jobs AS other "+
		"WHERE other.repository = jobs.repository AND other.number = jobs.number AND other.state = 'waiting' "+
		"AND other.queued > jobs.queued) AS newer))", millis(ready), reason)
}

// Finish ends the job in one of the states after "running".
func (s *Store) Finish(ctx context.Context, lease Lease, state, reason string) error {
	switch state {
	case "done", "skipped", "refused", "failed":
	default:
		return fmt.Errorf("a job cannot end as %q", state)
	}
	return s.held(ctx, lease, "state = ?, reason = ?, estimate = 0", state, reason)
}

// held changes a job only if the lease still holds.
func (s *Store) held(ctx context.Context, lease Lease, change string, values ...any) error {
	// "change" is one of the texts in this package, never something from outside.
	result, err := s.db.ExecContext(ctx, "UPDATE jobs SET "+change+" WHERE id = ? AND lease = ? AND state = 'running'",
		append(values, lease.Job, lease.number)...)
	return changed(result, err, ErrLeaseLost)
}

// KeepAnswer of the model, so that an interrupted review does not pay for it again.
func (s *Store) KeepAnswer(ctx context.Context, lease Lease, part, step int, data []byte) error {
	result, err := s.db.ExecContext(ctx, "INSERT INTO answers (job, part, step, data) SELECT id, ?, ?, ? FROM jobs "+
		"WHERE id = ? AND lease = ? AND state = 'running' ON CONFLICT DO UPDATE SET data = excluded.data",
		part, step, data, lease.Job, lease.number)
	return changed(result, err, ErrLeaseLost)
}

// Answer that was kept, or ErrUnknown.
func (s *Store) Answer(ctx context.Context, job int64, part, step int) (data []byte, err error) {
	err = s.db.QueryRowContext(ctx, "SELECT data FROM answers WHERE job = ? AND part = ? AND step = ?", job, part, step).Scan(&data)
	if errors.Is(err, sql.ErrNoRows) {
		err = ErrUnknown
	}
	return data, err
}
