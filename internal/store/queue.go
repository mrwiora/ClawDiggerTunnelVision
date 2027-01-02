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

const nextInQueue = "(SELECT COALESCE(MAX(queued), 0) + 1 FROM jobs)"

// Order is a wish for a review.
type Order struct {
	Repository int64
	Number     int // of the pull request, 0: the whole repository
	Head       string
	Requested  bool // by a person
	Force      bool // also beyond soft limits
	Deep       bool
	Payer      string    // whose own budget pays, see Budget
	Ready      time.Time // not before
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
func (s *Store) Add(ctx context.Context, order Order, now time.Time) (id int64, isNew bool, err error) {
	if order.Head == "" || order.Number < 0 {
		return 0, false, errors.New("no commit or no pull request")
	}
	err = s.write(ctx, func(ctx context.Context, tx *sql.Tx) error {
		if !order.Requested {
			var state string
			err := tx.QueryRowContext(ctx, "SELECT id, state FROM jobs WHERE repository = ? AND number = ? AND head = ? ORDER BY id DESC LIMIT 1",
				order.Repository, order.Number, order.Head).Scan(&id, &state)
			if err != nil && !errors.Is(err, sql.ErrNoRows) || err == nil && state != "superseded" {
				return err
			}
		}
		if _, err := tx.ExecContext(ctx, "UPDATE jobs SET state = 'superseded', reason = 'a newer job replaced it', estimate = 0 "+
			"WHERE repository = ? AND number = ? AND state = 'waiting'", order.Repository, order.Number); err != nil {
			return err
		}
		isNew = true
		if id != 0 {
			_, err := tx.ExecContext(ctx, "UPDATE jobs SET state = 'waiting', reason = '', crashes = 0, queued = "+nextInQueue+", ready = ? WHERE id = ?",
				millis(order.Ready), id)
			return err
		}
		return tx.QueryRowContext(ctx, "INSERT INTO jobs (repository, number, head, requested, force, deep, payer, state, queued, created, ready) "+
			"VALUES (?, ?, ?, ?, ?, ?, ?, 'waiting', "+nextInQueue+", ?, ?) RETURNING id", order.Repository, order.Number, order.Head, order.Requested,
			order.Force, order.Deep, order.Payer, millis(now), millis(order.Ready)).Scan(&id)
	})
	return id, isNew, err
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
RETURNING id, lease, repository, number, head, requested, force, deep, payer, created, ready, crashes`,
			millis(now.Add(lease)), at, at, at).Scan(&job.Job, &job.number, &job.Repository, &job.Number, &job.Head,
			&job.Requested, &job.Force, &job.Deep, &job.Payer, &created, &ready, &job.Crashes)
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
