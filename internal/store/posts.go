package store

import (
	"context"
	"database/sql"
	"errors"
	"time"
)

// Post is a result that waits to be written to the platform.
type Post struct {
	Job          int64
	RepositoryID int64
	Repository   string // the name that it has now
	Platform     int64  // its number there
	Number       int
	Head         string
	Target       string
	Data         []byte
	Settings     []byte
	Guide        string // as JSON, empty: nobody has asked the model, "null": it gave no answer
	NewGuide     bool   // a person wants a new one
	Attempts     int
	Newer        bool    // a newer review of the pull request replaces it
	Standing     []int64 // the jobs up to the last review that stands in the pull request
}

// NextPost that is ready, or nil. It stays the next one until it is finished or postponed, also after a restart.
func (s *Store) NextPost(ctx context.Context, platform string, now time.Time) (*Post, error) {
	found := &Post{}
	err := s.db.QueryRowContext(ctx, `SELECT jobs.id, jobs.repository, name, repositories.number, jobs.number, head, target, data, settings, guide, new_guide,
    posts.attempts, EXISTS (SELECT 1 FROM posts AS other JOIN jobs AS of ON of.id = other.job
        WHERE of.repository = jobs.repository AND of.number = jobs.number AND of.queued > jobs.queued)
FROM posts JOIN jobs ON jobs.id = posts.job JOIN reviews ON reviews.job = jobs.id JOIN repositories ON repositories.id = jobs.repository
WHERE posts.state = 'waiting' AND posts.ready <= ? AND platform = ? AND key IS NOT NULL ORDER BY jobs.id LIMIT 1`, millis(now), platform).
		Scan(&found.Job, &found.RepositoryID, &found.Repository, &found.Platform, &found.Number, &found.Head, &found.Target, &found.Data, &found.Settings,
			&found.Guide, &found.NewGuide, &found.Attempts, &found.Newer)
	if errors.Is(err, sql.ErrNoRows) {
		return nil, nil //nolint:nilnil // described above
	}
	if err != nil {
		return nil, err
	}
	// The order in the queue counts, because a job whose commit comes back waits again with its old number.
	found.Standing, err = s.numbers(ctx, "SELECT id FROM jobs WHERE repository = ?1 AND number = ?2 AND queued <= (SELECT MAX(queued) FROM jobs JOIN posts ON job = id "+
		"WHERE repository = ?1 AND number = ?2 AND queued < (SELECT queued FROM jobs WHERE id = ?3) AND (posts.state = 'done' OR verdict <> ''))",
		found.RepositoryID, found.Number, found.Job)
	return found, err
}

// PostponePost after a failure.
func (s *Store) PostponePost(ctx context.Context, job int64, ready time.Time, reason string) error {
	_, err := s.db.ExecContext(ctx, "UPDATE posts SET ready = ?, reason = ?, attempts = attempts + 1 WHERE job = ?", millis(ready), reason, job)
	return err
}

// EndPost that is not written, and keeps what stands on the platform from before.
func (s *Store) EndPost(ctx context.Context, job int64, state, reason string) error {
	_, err := s.db.ExecContext(ctx, "UPDATE posts SET state = ?, reason = ? WHERE job = ?", state, reason, job)
	return err
}

// KeepGuide of the model, as JSON. The next attempts do not ask it again.
func (s *Store) KeepGuide(ctx context.Context, job int64, guide string) error {
	_, err := s.db.ExecContext(ctx, "UPDATE posts SET guide = ?, new_guide = 0 WHERE job = ?", guide, job)
	return err
}

// EarlierFix is what an earlier review has found fixed, as the engine has written it.
type EarlierFix struct {
	Head string // the commit
	Data []byte
}

// EarlierFixes of the same pull request before this job, the newest first.
func (s *Store) EarlierFixes(ctx context.Context, post *Post) (found []EarlierFix, err error) {
	rows, err := s.db.QueryContext(ctx, "SELECT jobs.head, value FROM reviews JOIN jobs ON jobs.id = job, json_each(data, '$.fixed') "+
		"WHERE repository = ? AND number = ? AND queued < (SELECT queued FROM jobs WHERE id = ?) AND json_each.type = 'object' ORDER BY queued DESC, key", post.RepositoryID, post.Number, post.Job)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	for rows.Next() {
		var one EarlierFix
		if err := rows.Scan(&one.Head, &one.Data); err != nil {
			return nil, err
		}
		found = append(found, one)
	}
	return found, rows.Err()
}
