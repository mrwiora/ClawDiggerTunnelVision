// Package wake leaves notes for the service: which repositories a webhook has named.
package wake

import (
	"os"
	"path/filepath"

	"github.com/the78mole/ClawDiggerTunnelVision/internal/repository"
)

// Folder holds one empty file per repository. The service takes them away.
type Folder string

// Name leaves a note. The caller has checked the name with repository.Valid.
func (f Folder) Name(name string) error {
	file, err := os.OpenFile(filepath.Join(string(f), repository.FileName(name)), os.O_CREATE|os.O_WRONLY, 0o600)
	if err != nil {
		return err
	}
	return file.Close()
}
