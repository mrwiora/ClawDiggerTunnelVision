package store

// @relation(REV-022, scope=file)

import (
	"context"
	"database/sql"
	"errors"
	"time"
)

// Sign says that a part of the service has just worked.
func (s *Store) Sign(ctx context.Context, name string, now time.Time) error {
	_, err := s.db.ExecContext(ctx, "INSERT INTO signs (name, at) VALUES (?, ?) ON CONFLICT DO UPDATE SET at = excluded.at", name, millis(now))
	return err
}

// LastSign of a part, zero: there was none.
func (s *Store) LastSign(ctx context.Context, name string) (at time.Time, err error) {
	var found int64
	err = s.db.QueryRowContext(ctx, "SELECT at FROM signs WHERE name = ?", name).Scan(&found)
	if errors.Is(err, sql.ErrNoRows) {
		return time.Time{}, nil
	}
	return time.UnixMilli(found), err
}

// Interrupted lets everything go on at once that an earlier run of the service had begun. Only the one who is sure that no
// other one runs may call this. Gives how many reviews there are.
func (s *Store) Interrupted(ctx context.Context) (count int64, err error) {
	err = s.write(ctx, func(ctx context.Context, tx *sql.Tx) error {
		for _, query := range []string{"UPDATE posts SET guide_until = 0 WHERE guide_until > 0",
			// Nobody knows whether these have happened.
			"UPDATE actions SET state = 'failed', answer = 'The service was interrupted. Look whether it has happened.' WHERE state = 'running'"} {
			if _, err := tx.ExecContext(ctx, query); err != nil {
				return err
			}
		}
		result, err := tx.ExecContext(ctx, "UPDATE jobs SET lease_until = 0 WHERE state = 'running'")
		if err != nil {
			return err
		}
		count, err = result.RowsAffected()
		return err
	})
	return count, err
}

// Listed is a job for people.
type Listed struct {
	ID         int64
	Repository string
	Number     int // 0: the whole repository
	Head       string
	State      string
	Reason     string
	Ready      time.Time
	Cost       Money
	Lines      int
	Post       string // state of its result on the platform, empty: it does not go there
	PostReason string
}

// Newest jobs, the last one first.
func (s *Store) Newest(ctx context.Context, count int) (found []Listed, err error) {
	rows, err := s.db.QueryContext(ctx, "SELECT jobs.id, name, jobs.number, head, jobs.state, jobs.reason, jobs.ready, "+
		"(SELECT COALESCE(SUM(cost), 0) FROM spending WHERE job = jobs.id), COALESCE(lines, 0), COALESCE(posts.state, ''), COALESCE(posts.reason, '') "+
		"FROM jobs JOIN repositories ON repositories.id = repository LEFT JOIN reviews ON reviews.job = jobs.id LEFT JOIN posts ON posts.job = jobs.id "+
		"ORDER BY queued DESC LIMIT ?", count)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	for rows.Next() {
		var one Listed
		var ready int64
		if err := rows.Scan(&one.ID, &one.Repository, &one.Number, &one.Head, &one.State, &one.Reason, &ready, &one.Cost, &one.Lines, &one.Post, &one.PostReason); err != nil {
			return nil, err
		}
		one.Ready = time.UnixMilli(ready)
		found = append(found, one)
	}
	return found, rows.Err()
}

// Text of a review for people, or ErrUnknown.
func (s *Store) Text(ctx context.Context, job int64) (title, text string, err error) {
	err = s.db.QueryRowContext(ctx, "SELECT name || IIF(jobs.number > 0, '#' || jobs.number, '') || ' ' || title, text FROM reviews JOIN jobs ON jobs.id = job "+
		"JOIN repositories ON repositories.id = repository WHERE job = ?", job).Scan(&title, &text)
	if errors.Is(err, sql.ErrNoRows) {
		err = ErrUnknown
	}
	return title, text, err
}

// GiveUpChecks of a repository whose platform refuses them, after it was deactivated. Otherwise it would never be finished.
func (s *Store) GiveUpChecks(ctx context.Context, repository int64) error {
	_, err := s.db.ExecContext(ctx, "UPDATE checks SET run = 0 WHERE job IN (SELECT id FROM jobs WHERE repository = ?)", repository)
	return err
}
