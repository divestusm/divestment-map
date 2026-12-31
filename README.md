# Palestine Divestment Map

An interactive map of US four-year colleges and their ties to the occupation: weapons research, military and police contracts, israeli institutions, endowments, tech, lobbying and their boards. Every tie links to a public source.

**[https://map.divestusm.org](https://map.divestusm.org)**

## Evidence

- **Documented:** a primary source, such as a contract, filing or the school's own page.
- **Reported:** credible reporting.
- **Lead:** worth checking, not confirmed yet.
- **Not counted:** background that is not a tie, such as a divestment or a student demand (`"tier": "context"` in `schools.json`).

## Suggesting a tie

1. Open a school on the map and press **Suggest a tie**, or open a new issue with the "Suggest a tie" form.
2. Fill in the category, evidence tier, a short title, the detail and at least one public source link.
3. A maintainer reviews it. Adding the `approved` label makes a GitHub Action add the tie to `schools.json` and open a pull request.
4. The tie goes live once that pull request is merged.

Something wrong or does not take a submission, please open an issue.

## Adding a school

If a school is missing, search for it on the map and press **School not listed? Add it**, or open a new issue with the "Add a school" form. A maintainer adds the `approved` label, which opens a pull request. The school goes live once that is merged, marked as not yet researched.

## Files

- `index.html`: the map
- `schools.json`: one school per line. A school's "Last checked" date updates by itself when a suggested tie is added or a tie is removed. After other research, set `"checked": "YYYY-MM"` on the school (without it, the map shows December 2026)
- `map.json`: `schools.json` without the long text, so the map loads fast. Don't edit it; a GitHub Action rebuilds it when `schools.json` changes (or run `python3 scripts/build_map.py`)
- `states.json`: state shapes
