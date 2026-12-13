// Command record writes what Go's regexp answers for each regex case.
//
// It reads the cases from standard input, one JSON object to a line,
// and writes each one to the file its argument names, with
// Go's answer added.  The first line says which Go recorded them.
// record.py, beside it, makes the cases and runs it:
//
//	python -m tests.unit.regex_go.record
package main

import (
	"bufio"
	"encoding/json"
	"os"
	"regexp"
	"runtime"
)

// answer adds Go's answer to one case.
func answer(item map[string]any) {
	kind := item["kind"].(string)
	text, _ := item["text"].(string)
	if kind == "escape" {
		item["result"] = regexp.QuoteMeta(text)
		return
	}
	compiled, err := regexp.Compile(item["pattern"].(string))
	if err != nil {
		item["error"] = err.Error()
		return
	}
	switch kind {
	case "compile", "refuse":
		item["taken"] = true
	case "match":
		matches := [][]any{}
		for _, spans := range compiled.FindAllStringSubmatchIndex(text, -1) {
			groups := []any{}
			for index := 0; index < len(spans); index += 2 {
				if spans[index] < 0 {
					groups = append(groups, nil)
				} else {
					groups = append(groups, text[spans[index]:spans[index+1]])
				}
			}
			matches = append(matches, groups)
		}
		item["matches"] = matches
	case "split":
		item["pieces"] = compiled.Split(text, -1)
	case "replace":
		replacement := item["replacement"].(string)
		item["result"] = compiled.ReplaceAllString(text, replacement)
	default:
		panic("unknown kind of case: " + kind)
	}
}

func check(err error) {
	if err != nil {
		panic(err)
	}
}

func main() {
	out, err := os.Create(os.Args[1])
	check(err)
	writer := bufio.NewWriter(out)
	encoder := json.NewEncoder(writer)
	encoder.SetEscapeHTML(false)
	check(encoder.Encode(map[string]any{
		"kind": "version",
		"go":   runtime.Version(),
	}))
	scanner := bufio.NewScanner(os.Stdin)
	scanner.Buffer(make([]byte, 1<<20), 1<<24)
	for scanner.Scan() {
		var item map[string]any
		check(json.Unmarshal(scanner.Bytes(), &item))
		answer(item)
		check(encoder.Encode(item))
	}
	check(scanner.Err())
	check(writer.Flush())
	check(out.Close())
}
