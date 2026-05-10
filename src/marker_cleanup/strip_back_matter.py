"""
Strip Back Matter
=================
Remove low-value back-matter sections from marker_output markdown files.
Default: strip only the Index (page references meaningless after reflow).
Optional: also strip References, Bibliography, Notes, List of Acronyms.

Strategy:
1. Scan for section headers that match known back-matter patterns
2. For each target section, delete from that header to the next top-level
   header of equal or lower depth (or end of file if none).
3. Report what was removed with line ranges.

Usage:
    python strip_back_matter.py perrow --dry-run
    python strip_back_matter.py perrow                       # strip index only
    python strip_back_matter.py perrow --sections index,bibliography
    python strip_back_matter.py --all                        # process all books
"""

import sys, io, os, re, argparse, shutil

if not isinstance(sys.stdout, io.TextIOWrapper) or sys.stdout.encoding != 'utf-8':
    try:
        sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')
    except Exception:
        pass


BASE_DIR = r"C:\Users\chris\OneDrive\Documents\Reading"
MARKER_OUTPUT = os.path.join(BASE_DIR, "marker_output")

ALL_BOOKS = {
    "polanyi": "Polanyi_Michael_The_Tacit_Dimension",
    "suchman": "Suchman-PlansAndSituatedActions",
    "hochschild": "the-managed-heart-arlie-russell-hochschild",
    "bowker": "Bowker-1999-Sorting-Things-Out-Classification-and-Its-Consequences",
    "scott": "Seeing Like a State - James C. Scott",
    "perrow": "Normal-Accidents-Perrow-decrypted",
}


# ─── Section Patterns ────────────────────────────────────────────────────────

# Map canonical section name → regex patterns that match the heading
SECTION_PATTERNS = {
    'index': [
        r'^#+\s*INDEX\s*$',
        r'^#+\s*Index\s*$',
        r'^#+\s*\*\*Index\*\*\s*$',
        r'^#+\s*Subject Index\s*$',
        r'^#+\s*Name Index\s*$',
    ],
    'bibliography': [
        r'^#+\s*BIBLIOGRAPHY\s*$',
        r'^#+\s*Bibliography\s*$',
        r'^#+\s*Selected Bibliography\s*$',
        r'^#+\s*Annotated Bibliography\s*$',
    ],
    'references': [
        r'^#+\s*REFERENCES\s*$',
        r'^#+\s*References\s*$',
        r'^#+\s*Works Cited\s*$',
        r'^#+\s*References Cited\s*$',
    ],
    'notes': [
        r'^#+\s*NOTES\s*$',
        r'^#+\s*Notes\s*$',
        r'^#+\s*Endnotes\s*$',
    ],
    'acronyms': [
        r'^#+\s*LIST OF ACRONYMS\s*$',
        r'^#+\s*List of Acronyms\s*$',
        r'^#+\s*Acronyms\s*$',
        r'^#+\s*Abbreviations\s*$',
        r'^#+\s*List of Abbreviations\s*$',
    ],
}

DEFAULT_STRIP = ['index']


# ─── Section Detection ───────────────────────────────────────────────────────

def heading_depth(line):
    """Return number of # in a markdown heading, or 0 if not a heading."""
    stripped = line.strip()
    m = re.match(r'^(#{1,6})\s', stripped)
    return len(m.group(1)) if m else 0


def find_section_start(lines, section_name):
    """Find the line index where a named section starts. Return (line_idx, depth) or None."""
    patterns = SECTION_PATTERNS.get(section_name, [])
    for i, line in enumerate(lines):
        for pat in patterns:
            if re.match(pat, line.strip(), re.IGNORECASE):
                return i, heading_depth(line)
    return None


def find_section_end(lines, start_idx, start_depth):
    """Find where a section ends: next heading at <= start_depth, or end of file."""
    for i in range(start_idx + 1, len(lines)):
        depth = heading_depth(lines[i])
        if depth > 0 and depth <= start_depth:
            return i
    return len(lines)


# ─── Main Processing ─────────────────────────────────────────────────────────

def strip_sections(content, sections_to_strip, dry_run=False):
    """Strip the specified sections from markdown content.
    Returns (new_content, report)."""
    lines = content.split('\n')
    report = []

    # Collect all strip ranges (so we can apply in reverse order)
    strip_ranges = []
    for section_name in sections_to_strip:
        result = find_section_start(lines, section_name)
        if result is None:
            report.append({
                'section': section_name,
                'status': 'not_found',
                'lines_removed': 0,
            })
            continue

        start_idx, start_depth = result
        end_idx = find_section_end(lines, start_idx, start_depth)

        strip_ranges.append((start_idx, end_idx, section_name))
        report.append({
            'section': section_name,
            'status': 'found',
            'start_line': start_idx + 1,
            'end_line': end_idx,
            'lines_removed': end_idx - start_idx,
            'preview': lines[start_idx].strip()[:80],
        })

    # Apply strips in reverse order so indices remain valid
    strip_ranges.sort(key=lambda x: -x[0])
    for start, end, name in strip_ranges:
        del lines[start:end]

    return '\n'.join(lines), report


def process_file(md_path, sections=None, dry_run=False, backup=True):
    """Process a single markdown file."""
    sections = sections or DEFAULT_STRIP

    if not os.path.exists(md_path):
        print(f"ERROR: File not found: {md_path}")
        return None

    print(f"\n{'='*60}")
    print(f"Processing: {os.path.basename(md_path)}")
    print(f"Sections to strip: {sections}")
    print(f"{'='*60}")

    with open(md_path, 'r', encoding='utf-8') as f:
        original = f.read()

    cleaned, report = strip_sections(original, sections, dry_run=dry_run)

    # Print report
    for r in report:
        if r['status'] == 'not_found':
            print(f"  {r['section']:15s}  NOT FOUND")
        else:
            lines_removed = r['lines_removed']
            preview = r.get('preview', '')
            print(f"  {r['section']:15s}  lines {r['start_line']}-{r['end_line']} "
                  f"({lines_removed} lines removed)")
            if preview:
                print(f"                 └─ {preview}")

    delta = len(original) - len(cleaned)
    print(f"\n  Before: {len(original):>10,} chars")
    print(f"  After:  {len(cleaned):>10,} chars")
    print(f"  Delta:  {delta:>10,} chars ({delta/max(1,len(original))*100:.1f}%)")

    if dry_run:
        print(f"\n  [DRY RUN] No files modified.")
        return report

    if backup:
        backup_path = md_path + ".bak.backmatter"
        if not os.path.exists(backup_path):
            shutil.copy2(md_path, backup_path)
            print(f"\n  Backup: {os.path.basename(backup_path)}")

    with open(md_path, 'w', encoding='utf-8') as f:
        f.write(cleaned)
    print(f"  Written: {os.path.basename(md_path)}")

    return report


def find_book_markdown(book_key):
    if book_key not in ALL_BOOKS:
        return None
    subdir = ALL_BOOKS[book_key]
    path = os.path.join(MARKER_OUTPUT, book_key, subdir, f"{subdir}.md")
    return path if os.path.exists(path) else None


def process_all_books(sections=None, dry_run=False):
    results = {}
    for book_key in ALL_BOOKS:
        path = find_book_markdown(book_key)
        if not path:
            print(f"SKIP {book_key}: markdown not found")
            continue
        results[book_key] = process_file(path, sections=sections, dry_run=dry_run)
    return results


def main():
    parser = argparse.ArgumentParser(description="Strip back-matter sections from markdown")
    parser.add_argument("book", nargs='?', help="Book key (e.g., 'perrow') or file path")
    parser.add_argument("--all", action="store_true", help="Process all books")
    parser.add_argument("--sections", default="index",
                        help="Comma-separated section names to strip "
                             "(choices: index,bibliography,references,notes,acronyms)")
    parser.add_argument("--dry-run", action="store_true", help="Preview only")
    parser.add_argument("--no-backup", action="store_true", help="Skip .bak file")
    args = parser.parse_args()

    sections = [s.strip().lower() for s in args.sections.split(',') if s.strip()]

    # Validate section names
    valid = set(SECTION_PATTERNS.keys())
    invalid = [s for s in sections if s not in valid]
    if invalid:
        print(f"ERROR: Unknown sections: {invalid}")
        print(f"Valid: {sorted(valid)}")
        return

    if args.all:
        process_all_books(sections=sections, dry_run=args.dry_run)
    elif args.book:
        if args.book in ALL_BOOKS:
            path = find_book_markdown(args.book)
            if not path:
                print(f"Markdown not found for book: {args.book}")
                return
            process_file(path, sections=sections, dry_run=args.dry_run,
                         backup=not args.no_backup)
        else:
            process_file(args.book, sections=sections, dry_run=args.dry_run,
                         backup=not args.no_backup)
    else:
        parser.print_help()


if __name__ == "__main__":
    main()
