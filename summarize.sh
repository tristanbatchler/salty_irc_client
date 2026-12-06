#!/bin/sh

output_file="ProjectSummary.md"

printf '%s\n' "# Project Summary" >"$output_file"

git ls-files | sort -u | while IFS= read -r file; do
    case "$file" in
        ProjectSummary.md|summarize.sh|tests/*) continue ;;
    esac

    case "$file" in
        *.py|*.toml) ;;
        *) continue ;;
    esac

    case "$file" in
        *.py) lang="python" ;;
        *.toml) lang="toml" ;;
        *) lang="" ;;
    esac

    printf '\n## %s\n' "$file" >>"$output_file"
    printf '```%s\n' "$lang" >>"$output_file"
    # `read` returns non-zero on the final line when it lacks a
    # trailing newline, so fall back to testing for a non-empty
    # line to avoid dropping that last line.
    while IFS= read -r line || [ -n "$line" ]; do
        printf '%s\n' "$line"
    done <"$file" >>"$output_file"
    printf '```\n' >>"$output_file"
done
