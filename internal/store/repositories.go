package store

import (
	"context"
	"database/sql"
	"errors"
	"fmt"
	"strings"
	"time"

	"github.com/the78mole/ClawDiggerTunnelVision/internal/repository"
)

// See a repository under this name. Its data belongs to the number, so it stays after a new name, and a repository that
// takes over the name of another one begins without any. isNew: it was not known before.
func (s *Store) See(ctx context.Context, id int64, name string, now time.Time) (isNew bool, err error) {
	if id <= 0 || !repository.Valid(name) {
		return false, fmt.Errorf("no repository: %d %q", id, name)
	}
	key := strings.ToLower(name)
	err = s.write(ctx, func(ctx context.Context, tx *sql.Tx) error {
		if _, err := tx.ExecContext(ctx, "UPDATE repositories SET key = NULL WHERE key = ? AND id != ?", key, id); err != nil {
			return err
		}
		if err := tx.QueryRowContext(ctx, "SELECT NOT EXISTS (SELECT 1 FROM repositories WHERE id = ?)", id).Scan(&isNew); err != nil {
			return err
		}
		_, err := tx.ExecContext(ctx, "INSERT INTO repositories (id, name, key, first_seen) VALUES (?, ?, ?, ?) "+
			"ON CONFLICT (id) DO UPDATE SET name = excluded.name, key = excluded.key", id, name, key, millis(now))
		return err
	})
	return isNew, err
}

// Repository gives the number that belongs to a name now.
func (s *Store) Repository(ctx context.Context, name string) (id int64, err error) {
	err = s.db.QueryRowContext(ctx, "SELECT id FROM repositories WHERE key = ?", strings.ToLower(name)).Scan(&id)
	if errors.Is(err, sql.ErrNoRows) {
		err = ErrUnknown
	}
	return id, err
}
