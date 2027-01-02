package publish

import (
	"encoding/json"
	"fmt"
	"slices"
	"strings"
)

// Finding of a review, as the engine writes it.
type Finding struct {
	Kind     string  `json:"kind"` // defect or clean_code
	Rule     string  `json:"rule"`
	Severity string  `json:"severity"`
	Path     string  `json:"path"`
	Line     int     `json:"line"` // 0: the file as a whole
	Title    string  `json:"title"`
	Text     string  `json:"text"`
	Analyser string  `json:"analyser"`
	Search   *int    `json:"search"` // 0: a fixed check, without the model
	Origin   *Origin `json:"origin"`
	Security bool    `json:"security"` // whether the model takes it for a security hole
}

// Origin is where an earlier review has found it.
type Origin struct {
	Job    int64  `json:"job"`
	Number *int   `json:"number"`
	Path   string `json:"path"`
	Line   int    `json:"line"`
}

func (f Finding) blocks() bool { return f.Kind == "defect" && f.Severity != "low" }

func (f Finding) isFixedCheck() bool { return f.Search != nil && *f.Search == 0 }

// stands says whether one of these reviews has brought it into the pull request.
func (f Finding) stands(standing []int64) bool {
	return f.Origin != nil && slices.Contains(standing, f.Origin.Job)
}

// mark names a finding by the review that found it and its place there. job and number are for a new one.
func (f Finding) mark(job int64, number int) string {
	if f.Origin != nil {
		if f.Origin.Number == nil {
			return ""
		}
		job, number = f.Origin.Job, *f.Origin.Number
	}
	return fmt.Sprintf(findingMark+"%d-%d -->", job, number)
}

// Fixed finding of an earlier review.
type Fixed struct {
	Finding Finding `json:"finding"`
	Reason  string  `json:"reason"`
}

// Report of an analyser.
type Report struct {
	Tool     string            `json:"tool"`
	Files    int               `json:"files"`
	State    string            `json:"state"`
	Messages []json.RawMessage `json:"messages"`
}

// Usage in tokens.
type Usage struct {
	Input      int64 `json:"input"`
	Output     int64 `json:"output"`
	CacheWrite int64 `json:"cache_write"`
	CacheRead  int64 `json:"cache_read"`
	Calls      int64 `json:"calls"`
}

func (u Usage) plus(other Usage) Usage {
	return Usage{u.Input + other.Input, u.Output + other.Output, u.CacheWrite + other.CacheWrite, u.CacheRead + other.CacheRead, u.Calls + other.Calls}
}

// Review as the engine writes it.
type Review struct {
	Head         string      `json:"head"`
	Base         string      `json:"base"`
	Since        string      `json:"since"`
	Model        string      `json:"model"`
	Cost         float64     `json:"cost"` // dollars
	Lines        int         `json:"reviewed_lines"`
	Usage        Usage       `json:"usage"`
	Findings     []Finding   `json:"findings"`
	Fixed        []Fixed     `json:"fixed"`
	Reports      []Report    `json:"reports"`
	Requirements []string    `json:"requirements"`
	Criteria     []Criterion `json:"criteria"`
	// Only for whole repositories.
	Parts   struct{ Done, Total int } `json:"parts"`
	LeftOut []string                  `json:"left_out"`
}

// Criterion of the OpenSSF.
type Criterion struct {
	Name  string   `json:"name"`
	State string   `json:"state"`
	Note  string   `json:"note"`
	Files []string `json:"files"`
}

// Described is the reviewer's guide of the small model.
type Described struct {
	Summary string  `json:"summary"`
	Parts   []Part  `json:"parts"`
	Cut     bool    `json:"cut"` // whether it covers only the first part of the change
	Model   string  `json:"model"`
	Dollars float64 `json:"dollars"`
	Usage   Usage   `json:"usage"`
}

// Part of a change, in the order in which it is best read.
type Part struct {
	Title string   `json:"title"`
	Text  string   `json:"text"`
	Files []string `json:"files"`
}

var principles = map[string]string{
	"CC-RED-01": "DRY", "CC-RED-02": "KISS", "CC-RED-03": "BOO", "CC-RED-04": "FCOI", "CC-RED-05": "IOSP", "CC-RED-06": "RCA",
	"CC-ORA-01": "SLA", "CC-ORA-02": "SRP", "CC-ORA-03": "SOC", "CC-ORA-04": "SCC", "CC-YEL-01": "ISP", "CC-YEL-02": "DIP",
	"CC-YEL-03": "LSP", "CC-YEL-04": "POLA", "CC-YEL-05": "IHP", "CC-GRN-01": "OCP", "CC-GRN-02": "TDA", "CC-GRN-03": "LOD",
	"CC-BLU-01": "IRD", "CC-BLU-02": "YAGNI", "CC-BLU-03": "COMP",
}

// principle is the abbreviation of the one behind a clean code remark, empty for everything else. The model writes the rule,
// and sometimes adds its name to the ID.
//
// @relation(REV-101, scope=function)
func (f Finding) principle() string {
	rule := strings.TrimSpace(f.Rule)
	const id = len("CC-RED-01")
	if f.Kind != "clean_code" || len(rule) < id {
		return ""
	}
	return principles[rule[:id]]
}

func principlePage(name string, german bool) string {
	language := ""
	if german {
		language = "_de"
	}
	return home + "/blob/main/docs/clean-code" + language + ".md#" + strings.ToLower(name)
}
