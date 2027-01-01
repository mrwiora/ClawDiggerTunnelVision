package engine

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"time"

	"github.com/the78mole/ClawDiggerTunnelVision/internal/claude"
	"github.com/the78mole/ClawDiggerTunnelVision/internal/model"
	"github.com/the78mole/ClawDiggerTunnelVision/internal/money"
	"github.com/the78mole/ClawDiggerTunnelVision/internal/store"
)

const (
	// A reservation ends after store.RequestLife, so the request has to be over by then.
	patience  = store.RequestLife - time.Minute
	batchPoll = time.Minute
	// How long to wait if the API has a problem.
	apiPause = 5 * time.Minute
)

// Pause ends the connection. The review goes on later, with the answers so far.
type Pause struct {
	Until  time.Time // zero: never
	Reason string
	API    bool // the API has a problem, which may not go away
	Limit  bool // has no room
	Hard   bool // is the limit, so no command helps
}

func (p *Pause) Error() string { return "the review pauses: " + p.Reason }

// Claude is the API.
type Claude interface {
	Send(ctx context.Context, request []byte) (*claude.Message, error)
	CreateBatch(ctx context.Context, request []byte) (string, error)
	Ended(ctx context.Context, batch string) (bool, error)
	Cancel(ctx context.Context, batch string) (bool, error)
	Result(ctx context.Context, batch string) (claude.Result, error)
}

// Payer asks the model for one review. Before every request it makes sure that the limits have room for it, and after it
// writes down what it has cost.
//
// It keeps every answer. After an interruption the engine begins again and asks the same, and gets the answers from here
// until it asks something new.
type Payer struct {
	Store  *store.Store
	Claude Claude
	Lease  store.Lease
	Part   int
	Limits store.Limits
	Model  string
	Batch  bool // half the price, and an unknown delay
	Hurry  bool // takes back what lies in a batch
	Now    func() time.Time
	step   int
}

// kept is a question with its answer, or with the batch that will have it.
type kept struct {
	Question string  `json:"question"`
	Batch    string  `json:"batch,omitempty"`
	Answer   *Answer `json:"answer,omitempty"`
}

// Message gives the answer to the next request of the engine.
func (p *Payer) Message(ctx context.Context, request *Request) (*Answer, error) {
	step := p.step
	p.step++
	sum := sha256.Sum256(request.Body)
	question := hex.EncodeToString(sum[:])
	known, err := p.load(ctx, step)
	if err != nil {
		return nil, err
	}
	if known.Question != question { // such as after a change of the lists
		if known.Batch != "" {
			if err := p.takeBack(ctx, known.Batch); err != nil {
				return nil, err
			}
		}
		known = kept{Question: question}
	}
	if known.Answer != nil {
		return known.Answer, nil
	}
	if known.Batch != "" {
		answer, err := p.fetch(ctx, step, known)
		if answer != nil || err != nil {
			return answer, err
		}
		return p.send(ctx, step, question, request) // the model has not begun with it
	}
	if p.Batch && !p.Hurry {
		return nil, p.order(ctx, step, question, request)
	}
	return p.send(ctx, step, question, request)
}

func (p *Payer) load(ctx context.Context, step int) (found kept, err error) {
	data, err := p.Store.Answer(ctx, p.Lease.Job, p.Part, step)
	if errors.Is(err, store.ErrUnknown) {
		return kept{}, nil
	}
	if err == nil {
		err = json.Unmarshal(data, &found)
	}
	return found, err
}

func (p *Payer) keep(ctx context.Context, step int, found kept) error {
	data, err := json.Marshal(found)
	if err != nil {
		return err
	}
	return p.Store.KeepAnswer(ctx, p.Lease, p.Part, step, data)
}

// reserve makes sure that the limits have room.
func (p *Payer) reserve(ctx context.Context, most money.Money) error {
	verdict, err := p.Store.Request(ctx, p.Lease, most, p.Limits, p.Now())
	if err != nil {
		return err
	}
	if !verdict.Start {
		return &Pause{Until: verdict.Ready, Reason: verdict.Reason, Limit: true, Hard: verdict.Hard}
	}
	return nil
}

// spend writes down a cost that the API has told, also if the review ends in this moment.
func (p *Payer) spend(ctx context.Context, used model.Usage, batched bool) error {
	cost, err := model.Cost(p.Model, used, batched)
	if err != nil {
		return err
	}
	return p.Store.Spend(context.WithoutCancel(ctx), p.Lease, p.Model, cost, p.Now())
}

func (p *Payer) send(ctx context.Context, step int, question string, request *Request) (*Answer, error) {
	if err := p.reserve(ctx, request.Most); err != nil {
		return nil, err
	}
	within, cancel := context.WithTimeout(ctx, patience)
	defer cancel()
	message, failed := p.Claude.Send(within, request.Body)
	used := model.Usage{}
	if message != nil {
		used = message.Usage
	}
	if err := p.spend(ctx, used, false); err != nil {
		return nil, err
	}
	if failed != nil {
		return nil, p.problem(ctx, failed)
	}
	answer := &Answer{Message: message.Data}
	return answer, p.keep(ctx, step, kept{Question: question, Answer: answer})
}

// order puts the request into a batch. Its answer comes later.
func (p *Payer) order(ctx context.Context, step int, question string, request *Request) error {
	if err := p.reserve(ctx, (request.Most+1)/2); err != nil {
		return err
	}
	id, err := p.Claude.CreateBatch(ctx, request.Body)
	if err != nil {
		if err := p.spend(ctx, model.Usage{}, true); err != nil {
			return err
		}
		return p.problem(ctx, err)
	}
	if err := p.keep(ctx, step, kept{Question: question, Batch: id}); err != nil {
		// Somebody else has the job now, and does not know this batch.
		return errors.Join(err, p.takeBack(context.WithoutCancel(ctx), id))
	}
	return p.waiting()
}

func (p *Payer) waiting() error {
	return &Pause{Until: p.Now().Add(batchPoll), Reason: "the answer comes in a batch"}
}

// fetch gives the answer of a batch, or nil if the request has to go out again.
func (p *Payer) fetch(ctx context.Context, step int, known kept) (*Answer, error) {
	ended, err := p.Claude.Ended(ctx, known.Batch)
	if err == nil && !ended {
		if p.Hurry {
			return nil, p.takeBack(ctx, known.Batch)
		}
		return nil, p.waiting()
	}
	var result claude.Result
	if err == nil {
		result, err = p.Claude.Result(ctx, known.Batch)
	}
	var api *claude.Error
	if errors.As(err, &api) && !api.Temporary() { // such as one that no longer exists
		result = claude.Result{Failed: api.Error()}
	} else if err != nil {
		return nil, p.problem(ctx, err)
	}
	if result.Failed != "" {
		if err := p.keep(ctx, step, kept{}); err != nil {
			return nil, err
		}
		return nil, Refused("the batch failed: " + result.Failed)
	}
	if result.Message == nil {
		return nil, nil //nolint:nilnil // described above
	}
	if err := p.spend(ctx, result.Message.Usage, true); err != nil {
		return nil, err
	}
	answer := &Answer{Message: result.Message.Data, Batched: true}
	return answer, p.keep(ctx, step, kept{Question: known.Question, Answer: answer})
}

// takeBack leaves the rest to Settle, because the API needs some time to cancel a batch.
func (p *Payer) takeBack(ctx context.Context, batch string) error {
	return p.Store.TakeBack(ctx, store.Batch{ID: batch, Job: p.Lease.Job, Model: p.Model})
}

// problem decides whether the review can go on later, or the engine has to know.
func (p *Payer) problem(ctx context.Context, err error) error {
	if ctx.Err() != nil {
		return ctx.Err()
	}
	var api *claude.Error
	if errors.As(err, &api) && !api.Temporary() {
		return Refused(api.Error())
	}
	return &Pause{Until: p.Now().Add(apiPause), Reason: err.Error(), API: true}
}

// Settle cancels the batches that were taken back, and writes down what they have cost all the same.
func Settle(ctx context.Context, from *store.Store, api Claude, now time.Time) error {
	batches, err := from.TakenBack(ctx)
	var problems []error
	for _, batch := range batches {
		if err := settle(ctx, from, api, batch, now); err != nil {
			problems = append(problems, fmt.Errorf("batch %s: %w", batch.ID, err))
		}
	}
	return errors.Join(append(problems, err)...)
}

func settle(ctx context.Context, from *store.Store, api Claude, batch store.Batch, now time.Time) error {
	ended, err := api.Ended(ctx, batch.ID)
	if err == nil && !ended {
		ended, err = api.Cancel(ctx, batch.ID)
	}
	var result claude.Result
	if err == nil {
		if !ended {
			return nil // next time
		}
		result, err = api.Result(ctx, batch.ID)
	}
	var problem *claude.Error
	if errors.As(err, &problem) && problem.Status == 404 { // nothing is known about it any more
		return from.Settle(ctx, batch, 0, now)
	}
	if err != nil {
		return err
	}
	var cost money.Money
	if result.Message != nil {
		if cost, err = model.Cost(batch.Model, result.Message.Usage, true); err != nil {
			return err
		}
	}
	return from.Settle(ctx, batch, cost, now)
}
