// Command clawdigger-broker keeps the keys and answers the service on a Unix socket.
package main

import (
	"context"
	"errors"
	"flag"
	"log/slog"
	"net/http"
	"time"

	"github.com/the78mole/ClawDiggerTunnelVision/internal/broker"
	"github.com/the78mole/ClawDiggerTunnelVision/internal/config"
	"github.com/the78mole/ClawDiggerTunnelVision/internal/control"
	"github.com/the78mole/ClawDiggerTunnelVision/internal/github"
	"github.com/the78mole/ClawDiggerTunnelVision/internal/run"
	"github.com/the78mole/ClawDiggerTunnelVision/internal/secret"
)

func main() {
	file := flag.String("config", "/etc/clawdigger/clawdigger.yml", "settings file")
	socket := flag.String("socket", "/run/broker/broker.sock", "Unix socket for the service")
	coordinator := flag.String("coordinator", "", "Unix socket of the coordinator, which knows where the service is active. Empty: the folder control does")
	flag.Parse()
	run.Main(func(ctx context.Context) error {
		handler, err := build(*file, *coordinator)
		if err != nil {
			return err
		}
		listener, err := run.ListenPrivate(*socket)
		if err != nil {
			return err
		}
		return run.Serve(ctx, listener, &http.Server{Handler: handler})
	})
}

func build(file, coordinator string) (http.Handler, error) {
	settings, err := config.Load(file)
	if err != nil {
		return nil, err
	}
	for _, one := range settings.Unknown {
		slog.Warn("left out, because this version does not know it", "file", file, "line", one.Line, "entry", one.Name)
	}
	if settings.ModelKeyFile == "" {
		return nil, errors.New("anthropic.api_key_file is missing in the settings")
	}
	appKey, err := secret.Read(settings.AppKeyFile)
	if err != nil {
		return nil, err
	}
	app, err := github.New(settings.URL, settings.AppID, appKey)
	if err != nil {
		return nil, err
	}
	modelKey, err := secret.Read(settings.ModelKeyFile)
	if err != nil {
		return nil, err
	}
	claude, err := broker.Claude(broker.ClaudeURL, modelKey)
	if err != nil {
		return nil, err
	}
	var active broker.Repositories = control.Repositories{Fixed: settings.Repositories, Folder: settings.Control, Now: time.Now}
	if coordinator != "" {
		active = broker.NewAsking(coordinator)
	}
	return broker.Handler(app, active, claude), nil
}
