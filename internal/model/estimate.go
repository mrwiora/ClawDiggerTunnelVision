package model

import (
	"fmt"
	"math"
	"slices"

	"github.com/the78mole/ClawDiggerTunnelVision/internal/money"
)

// Done is a finished review.
type Done struct {
	Lines int
	Cost  money.Money
}

// The model of the first reviews on a server, from which the guess is.
const reference = "claude-sonnet-5-6"

// Estimate what a review costs without batches. Most of it is reading the files around the change, so even a small one is
// not cheap. Once three reviews with the model are there, they say how good the guess is.
//
// @relation(REV-026, scope=function)
func Estimate(name string, lines int, earlier []Done) (money.Money, error) {
	if _, known := prices[name]; !known || lines < 0 {
		return 0, fmt.Errorf("no estimate for %d lines with %q", lines, name)
	}
	guess := func(lines int) float64 {
		return (0.70 + 0.0004*float64(lines)) * float64(prices[name].output) / float64(prices[reference].output)
	}
	var ratios []float64
	for _, one := range earlier {
		if one.Cost > 0 { // without the model, a review costs nothing
			ratios = append(ratios, float64(one.Cost)/float64(money.Dollar)/guess(one.Lines))
		}
	}
	usual := 1.0
	if count := len(ratios); count >= 3 {
		slices.Sort(ratios)
		usual = (ratios[(count-1)/2] + ratios[count/2]) / 2
	}
	return money.Money(math.Ceil(guess(lines) * usual * float64(money.Dollar))), nil
}
