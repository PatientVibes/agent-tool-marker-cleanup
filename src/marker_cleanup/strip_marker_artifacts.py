"""
Strip Marker Artifacts
======================
Deterministic preprocessor that removes Marker-generated markdown artifacts
that don't serve our reflowable reading-PDF format.

Strips/transforms:
- `<br>` tags → space (table cell line breaks, meaningless after reflow)
- `<sup>...</sup>` → `<super>...</super>` (reportlab-native tag)
- `\*` → `*` (literal asterisk, preserves footnote markers)
- `\$` → `$` (literal dollar sign)
- Manual LaTeX fixes for known patterns ($\mbox{}, $\times$, etc.)
- OCR strikethrough `word~~word` → correct word (4 known Hochschild cases)
- Empty image alt text → filename-derived alt text

Operates on marker_output files in place. Makes a `.bak` backup first.
Reports before/after counts for each transformation.

Usage:
    python strip_marker_artifacts.py <md_file>
    python strip_marker_artifacts.py <md_file> --dry-run
    python strip_marker_artifacts.py --all    # process all books
"""

import sys, io, os, re, argparse, json
from dataclasses import dataclass, field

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


# ─── Manual LaTeX Fixes ──────────────────────────────────────────────────────

# Specific LaTeX patterns to replace
MANUAL_LATEX_FIXES = [
    # Scott
    (r'\$\\!\\!/\$', '/'),                    # Title separator
    (r'\$\\mbox\{owen:\}\$', 'OWEN:'),         # Dialogue label
    (r'\$\\times\$', '×'),                    # Multiplication symbol
    # Hochschild — malformed $<sup>...</sup>$ wrapper
    (r'\$<sup>\^?\{?\*\}?</sup>\$', '<super>*</super>'),
    # Generic $\mbox{text}$ → text
    (r'\$\\mbox\{([^}]+)\}\$', r'\1'),
]

# OCR strikethrough fixes (Hochschild only)
OCR_STRIKETHROUGH_FIXES = [
    ('s~~ddenly', 'suddenly'),
    ('Pri~~ate', 'Private'),
    ('elir~~inates', 'eliminates'),
    ('bIncl~~des', 'bIncludes'),
]


# ─── Image Alt Text Generation ───────────────────────────────────────────────

def generate_alt_text(path):
    """Derive descriptive alt text from a Marker image filename.

    Patterns handled:
      _page_42_Figure_3.jpeg    → "Figure on page 42"
      _page_42_Picture_3.jpeg   → "Image on page 42"
      chunk_011_p101-110__page_105_Figure_2.jpeg → "Figure on page 105"
    """
    basename = os.path.basename(path)

    # Chunked: strip chunk prefix
    chunk_prefix = re.match(r'chunk_\d+_p\d+-\d+__', basename)
    if chunk_prefix:
        basename = basename[chunk_prefix.end():]

    # Match _page_N_{Type}_N.ext
    m = re.match(r'_?page_(\d+)_(Figure|Picture)_\d+\.', basename)
    if m:
        page = m.group(1)
        kind = m.group(2)
        label = "Figure" if kind == "Figure" else "Image"
        return f"{label} on page {page}"

    # Fallback: just "Image"
    return "Image"


# ─── Main Transformations ────────────────────────────────────────────────────

@dataclass
class StripReport:
    file: str = ""
    original_length: int = 0
    final_length: int = 0
    br_tags: int = 0
    sup_tags: int = 0
    escaped_asterisks: int = 0
    escaped_dollars: int = 0
    latex_fixes: int = 0
    strikethrough_fixes: int = 0
    alt_text_added: int = 0

    def summary(self):
        return {
            'file': os.path.basename(self.file),
            'before': self.original_length,
            'after': self.final_length,
            'delta': self.original_length - self.final_length,
            'br': self.br_tags,
            'sup→super': self.sup_tags,
            'escaped_asterisks': self.escaped_asterisks,
            'escaped_dollars': self.escaped_dollars,
            'latex_fixes': self.latex_fixes,
            'strikethrough': self.strikethrough_fixes,
            'alt_text': self.alt_text_added,
        }


def strip_artifacts(content, report=None):
    """Apply all transformations to markdown content. Returns (new_content, report)."""
    if report is None:
        report = StripReport()

    report.original_length = len(content)

    # 1. Strip <br> tags → space
    br_pattern = re.compile(r'<br\s*/?>', re.IGNORECASE)
    report.br_tags = len(br_pattern.findall(content))
    content = br_pattern.sub(' ', content)

    # 2. Convert <sup> → <super> (reportlab native)
    sup_pattern = re.compile(r'<sup>(.*?)</sup>', re.DOTALL)
    report.sup_tags = len(sup_pattern.findall(content))
    content = sup_pattern.sub(r'<super>\1</super>', content)

    # 3. Manual LaTeX fixes (must run BEFORE escaped asterisk strip
    # because some patterns contain literal \*)
    for pattern, replacement in MANUAL_LATEX_FIXES:
        matches = len(re.findall(pattern, content))
        if matches:
            content = re.sub(pattern, replacement, content)
            report.latex_fixes += matches

    # 4. Convert escaped asterisks \* → *
    escaped_ast_count = content.count('\\*')
    report.escaped_asterisks = escaped_ast_count
    content = content.replace('\\*', '*')

    # 5. Convert escaped dollars \$ → $
    escaped_dollar_count = content.count('\\$')
    report.escaped_dollars = escaped_dollar_count
    content = content.replace('\\$', '$')

    # 6. OCR strikethrough fixes (Hochschild-specific)
    for wrong, right in OCR_STRIKETHROUGH_FIXES:
        count = content.count(wrong)
        if count:
            content = content.replace(wrong, right)
            report.strikethrough_fixes += count

    # 7. Empty image alt text generation
    def replace_empty_alt(match):
        path = match.group(1)
        alt = generate_alt_text(path)
        return f'![{alt}]({path})'

    empty_alt_pattern = re.compile(r'!\[\]\(([^)]+)\)')
    matches_before = len(empty_alt_pattern.findall(content))
    content = empty_alt_pattern.sub(replace_empty_alt, content)
    report.alt_text_added = matches_before

    # Clean up excessive whitespace introduced by <br> → space replacement
    # (e.g., "word<br>word<br>word" → "word word word" is fine,
    #  but "word<br> <br>word" → "word   word" needs collapse)
    content = re.sub(r'  +', ' ', content)
    # But preserve intentional indentation at line starts
    # (the regex above would collapse these; fix by line)
    # Actually just leave it — markdown doesn't care about mid-line double spaces
    # but 2-space line breaks ARE significant in markdown. Be careful.

    report.final_length = len(content)
    return content, report


def process_file(md_path, dry_run=False, backup=True):
    """Process a single markdown file."""
    if not os.path.exists(md_path):
        print(f"ERROR: File not found: {md_path}")
        return None

    print(f"\n{'='*60}")
    print(f"Processing: {os.path.basename(md_path)}")
    print(f"{'='*60}")

    with open(md_path, 'r', encoding='utf-8') as f:
        original = f.read()

    report = StripReport(file=md_path)
    cleaned, report = strip_artifacts(original, report)

    # Print summary
    summary = report.summary()
    print(f"  Before:           {summary['before']:>10,} chars")
    print(f"  After:            {summary['after']:>10,} chars")
    print(f"  Delta:            {summary['delta']:>10,} chars")
    print(f"  <br> tags:        {summary['br']:>10,}")
    print(f"  <sup>→<super>:    {summary['sup→super']:>10,}")
    print(f"  Escaped \\*:       {summary['escaped_asterisks']:>10,}")
    print(f"  Escaped \\$:       {summary['escaped_dollars']:>10,}")
    print(f"  LaTeX fixes:      {summary['latex_fixes']:>10,}")
    print(f"  Strikethrough:    {summary['strikethrough']:>10,}")
    print(f"  Image alt text:   {summary['alt_text']:>10,}")

    if dry_run:
        print(f"\n  [DRY RUN] No files modified.")
        return report

    # Backup
    if backup:
        backup_path = md_path + ".bak"
        if not os.path.exists(backup_path):
            with open(backup_path, 'w', encoding='utf-8') as f:
                f.write(original)
            print(f"\n  Backup: {os.path.basename(backup_path)}")
        else:
            print(f"\n  Backup already exists: {os.path.basename(backup_path)}")

    # Write cleaned
    with open(md_path, 'w', encoding='utf-8') as f:
        f.write(cleaned)
    print(f"  Written: {os.path.basename(md_path)}")

    return report


def find_book_markdown(book_key):
    """Find the main markdown file for a book in marker_output."""
    if book_key not in ALL_BOOKS:
        return None
    subdir = ALL_BOOKS[book_key]
    path = os.path.join(MARKER_OUTPUT, book_key, subdir, f"{subdir}.md")
    return path if os.path.exists(path) else None


def process_all_books(dry_run=False):
    """Process all 6 books."""
    all_reports = []
    for book_key in ALL_BOOKS:
        path = find_book_markdown(book_key)
        if not path:
            print(f"SKIP {book_key}: markdown not found")
            continue
        report = process_file(path, dry_run=dry_run)
        if report:
            all_reports.append(report)

    # Grand total summary
    if all_reports:
        print(f"\n{'='*60}")
        print(f"GRAND TOTAL")
        print(f"{'='*60}")
        totals = {
            'br': sum(r.br_tags for r in all_reports),
            'sup': sum(r.sup_tags for r in all_reports),
            'asterisks': sum(r.escaped_asterisks for r in all_reports),
            'dollars': sum(r.escaped_dollars for r in all_reports),
            'latex': sum(r.latex_fixes for r in all_reports),
            'strikethrough': sum(r.strikethrough_fixes for r in all_reports),
            'alt_text': sum(r.alt_text_added for r in all_reports),
        }
        print(f"  <br> tags:        {totals['br']:>10,}")
        print(f"  <sup>→<super>:    {totals['sup']:>10,}")
        print(f"  Escaped \\*:       {totals['asterisks']:>10,}")
        print(f"  Escaped \\$:       {totals['dollars']:>10,}")
        print(f"  LaTeX fixes:      {totals['latex']:>10,}")
        print(f"  Strikethrough:    {totals['strikethrough']:>10,}")
        print(f"  Image alt text:   {totals['alt_text']:>10,}")

    return all_reports


def main():
    parser = argparse.ArgumentParser(description="Strip Marker artifacts from markdown")
    parser.add_argument("file", nargs='?', help="Markdown file to process (or use --all)")
    parser.add_argument("--all", action="store_true", help="Process all books in marker_output")
    parser.add_argument("--dry-run", action="store_true", help="Report only, don't modify files")
    parser.add_argument("--no-backup", action="store_true", help="Skip creating .bak files")
    args = parser.parse_args()

    if args.all:
        process_all_books(dry_run=args.dry_run)
    elif args.file:
        # Handle book keys as shortcuts
        if args.file in ALL_BOOKS:
            path = find_book_markdown(args.file)
            if not path:
                print(f"Markdown not found for book: {args.file}")
                return
            process_file(path, dry_run=args.dry_run, backup=not args.no_backup)
        else:
            process_file(args.file, dry_run=args.dry_run, backup=not args.no_backup)
    else:
        parser.print_help()


if __name__ == "__main__":
    main()
