"""
Markdown Cleaner — Detects issues in Marker-produced markdown and outputs
a structured list of proposed changes for AI review.

Does NOT modify files. Outputs a JSON changelist that can be:
1. Reviewed by AI for correctness
2. Applied if confirmed
3. Re-run iteratively until no issues found

Usage:
    # Detect issues
    python clean_markdown.py detect input.md --output issues.json

    # Apply confirmed fixes
    python clean_markdown.py apply input.md --fixes confirmed_fixes.json --output cleaned.md

    # Summary only (no JSON, just counts)
    python clean_markdown.py summary input.md
"""

import sys, io, os, re, json, argparse

if not isinstance(sys.stdout, io.TextIOWrapper) or sys.stdout.encoding != 'utf-8':
    try:
        sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')
    except Exception:
        pass


# ─── Issue Detectors ─────────────────────────────────────────────────────────
# Each detector returns a list of issues: {line, col, category, description,
#   original, proposed, confidence}

def detect_joined_words(lines):
    """Detect OCR artifacts where spaces are missing between words.
    e.g., 'parentsjoined' → 'parents joined'"""
    issues = []
    # Pattern: lowercase letter immediately followed by uppercase (mid-word)
    pattern = re.compile(r'([a-z])([A-Z][a-z])')
    for i, line in enumerate(lines):
        for match in pattern.finditer(line):
            # Skip known patterns: camelCase in code, proper nouns like McDonald
            context_start = max(0, match.start() - 10)
            context_end = min(len(line), match.end() + 10)
            context = line[context_start:context_end]

            # Get the full "word" containing the join
            word_match = re.search(r'\S*' + re.escape(match.group()) + r'\S*', line)
            word = word_match.group() if word_match else match.group()

            # Skip if it looks intentional (camelCase, known compounds)
            if any(skip in word.lower() for skip in ['mcdonald', 'macbook', 'javascript', 'github']):
                continue

            original = match.group()
            proposed = f"{match.group(1)} {match.group(2)}"

            issues.append({
                'line': i + 1,
                'col': match.start() + 1,
                'category': 'joined_words',
                'description': f'Missing space between words: "{word}"',
                'context': context,
                'original': original,
                'proposed': proposed,
                'confidence': 'medium',
            })
    return issues


def detect_duplicate_headings(lines):
    """Detect repeated headings (Marker picks up cover + half-title + title page)."""
    issues = []
    headings = []
    for i, line in enumerate(lines):
        match = re.match(r'^(#{1,3})\s+(.+)$', line.strip())
        if match:
            level = len(match.group(1))
            text = match.group(2).strip().lower()
            # Normalize: strip formatting
            clean = re.sub(r'[*_\[\]()]', '', text).strip()
            headings.append({'line': i + 1, 'level': level, 'text': clean, 'raw': line.strip()})

    # Find duplicates
    seen = {}
    for h in headings:
        key = h['text'][:40]  # Compare first 40 chars
        if key in seen:
            issues.append({
                'line': h['line'],
                'col': 1,
                'category': 'duplicate_heading',
                'description': f'Duplicate heading (first seen line {seen[key]["line"]})',
                'context': h['raw'],
                'original': h['raw'],
                'proposed': f'<!-- REMOVED DUPLICATE: {h["raw"]} -->',
                'confidence': 'high',
            })
        else:
            seen[key] = h
    return issues


def detect_empty_placeholders(lines):
    """Detect figure placeholders with no meaningful content."""
    issues = []
    pattern = re.compile(r'\[FIGURE:\s*\|\s*type:\s*image\s*\|\s*source page:\s*\?\]')
    for i, line in enumerate(lines):
        if pattern.search(line):
            issues.append({
                'line': i + 1,
                'col': 1,
                'category': 'empty_placeholder',
                'description': 'Empty figure placeholder with no label or page reference',
                'context': line.strip(),
                'original': line.strip(),
                'proposed': '',  # Remove entirely
                'confidence': 'high',
            })
    return issues


def detect_running_headers(lines):
    """Detect page headers/footers that leaked into body text.
    Patterns: bold text with page numbers, standalone numbers, repeated chapter titles."""
    issues = []
    for i, line in enumerate(lines):
        stripped = line.strip()

        # Pattern: "**123 Chapter Title**" or "**Chapter Title 123**"
        if re.match(r'^\*\*\d+\s+\w', stripped) or re.match(r'^\*\*\w.+\d+\*\*$', stripped):
            issues.append({
                'line': i + 1,
                'col': 1,
                'category': 'running_header',
                'description': 'Likely running header/page number leaked into text',
                'context': stripped,
                'original': stripped,
                'proposed': '',
                'confidence': 'medium',
            })

        # Pattern: standalone page number like "**x Preface**" or "**24**"
        if re.match(r'^\*\*[ivxlcdm]+\s+\w+\*\*$', stripped, re.IGNORECASE):
            issues.append({
                'line': i + 1,
                'col': 1,
                'category': 'running_header',
                'description': 'Roman numeral page header',
                'context': stripped,
                'original': stripped,
                'proposed': '',
                'confidence': 'high',
            })
    return issues


def detect_front_matter_noise(lines):
    """Detect copyright/ISBN/LOC data that shouldn't be in body text."""
    issues = []
    noise_patterns = [
        re.compile(r'ISBN[\s\-]*[\d\-X]+', re.IGNORECASE),
        re.compile(r'Library of Congress', re.IGNORECASE),
        re.compile(r'Cataloging.in.Publication', re.IGNORECASE),
        re.compile(r'Printed in the United States', re.IGNORECASE),
        re.compile(r'All [Rr]ights [Rr]eserved'),
        re.compile(r'ANSI/NISO'),
    ]
    for i, line in enumerate(lines):
        for pat in noise_patterns:
            if pat.search(line):
                issues.append({
                    'line': i + 1,
                    'col': 1,
                    'category': 'front_matter',
                    'description': f'Front matter noise: {pat.pattern}',
                    'context': line.strip()[:80],
                    'original': line.strip(),
                    'proposed': '',
                    'confidence': 'medium',
                })
                break  # One issue per line
    return issues


def detect_ocr_artifacts(lines):
    """Detect common OCR artifacts from Marker/Surya output.

    Key patterns:
    - Stray uppercase mid-word: 'satisfY' → 'satisfy' (lowercase the capital)
    - vV → w substitution: 'vVould' → 'Would', 'vVhen' → 'When'
    - Pattern: lowercase letter followed by uppercase followed by end-of-word
      (comma, period, space, end of line)
    """
    issues = []
    # Common words that legitimately have capitals (skip these patterns)
    legit_caps = {'iPhone', 'iPad', 'iMac', 'eBay', 'eBook', 'PhDs', 'PhD'}

    for i, line in enumerate(lines):
        # Pattern 1: vV sequence (OCR misreading 'W' as 'vV' at start of word)
        for match in re.finditer(r'\b(v)(V)([a-z]+)\b', line):
            original = match.group()
            # vV → W (capital W, since vV appears at word start — the V was uppercase)
            corrected = 'W' + match.group(3)
            context_start = max(0, match.start() - 15)
            context_end = min(len(line), match.end() + 15)
            issues.append({
                'line': i + 1,
                'col': match.start() + 1,
                'category': 'ocr_artifact',
                'description': 'vV should be w (OCR misread)',
                'context': line[context_start:context_end],
                'original': original,
                'proposed': corrected,
                'confidence': 'high',
            })

        # Pattern 2: Stray uppercase at end of word (before punctuation/space)
        # e.g., 'satisfY,' → 'satisfy,', 'telL ' → 'tell '
        for match in re.finditer(r'([a-z]{2,})([A-Z])(?=[,\.;\:\s\)"\']|$)', line):
            original = match.group(1) + match.group(2)

            # Skip if this word is in the legitimate caps list
            if original in legit_caps:
                continue

            # Skip if next char makes this a valid word start
            # (e.g., "The" at start of sentence)
            # Only flag if the "word" is at least 3 chars
            if len(match.group(1)) < 2:
                continue

            corrected = match.group(1) + match.group(2).lower()
            context_start = max(0, match.start() - 15)
            context_end = min(len(line), match.end() + 15)
            issues.append({
                'line': i + 1,
                'col': match.start() + 1,
                'category': 'ocr_artifact',
                'description': 'Stray uppercase at end of word',
                'context': line[context_start:context_end],
                'original': original,
                'proposed': corrected,
                'confidence': 'medium',
            })

        # Pattern 3: Uppercase in middle of lowercase word
        # e.g., 'classifYing' → 'classifying', 'catOloguing' → 'cataloguing'
        for match in re.finditer(r'\b([a-z]{2,})([A-Z])([a-z]{2,})\b', line):
            original = match.group()

            # Skip Mc/Mac/De/Di/Le/La/Van/Von prefixed names
            if re.match(r'^(mc|mac|de|di|le|la|van|von|du|d\')', match.group(1).lower()):
                continue

            # Skip common camelCase tech terms
            if original in legit_caps or original.lower() in ('javascript', 'typescript', 'github', 'youtube'):
                continue

            corrected = match.group(1) + match.group(2).lower() + match.group(3)
            context_start = max(0, match.start() - 15)
            context_end = min(len(line), match.end() + 15)
            issues.append({
                'line': i + 1,
                'col': match.start() + 1,
                'category': 'ocr_artifact',
                'description': 'Uppercase mid-word (likely OCR substitution)',
                'context': line[context_start:context_end],
                'original': original,
                'proposed': corrected,
                'confidence': 'medium',
            })

    return issues


def detect_broken_paragraphs(lines):
    """Detect lines that look like they should be joined (mid-sentence breaks)."""
    issues = []
    for i in range(len(lines) - 1):
        current = lines[i].strip()
        next_line = lines[i + 1].strip()

        # Skip empty lines, headings, lists, blockquotes, figures
        if not current or not next_line:
            continue
        if current.startswith('#') or next_line.startswith('#'):
            continue
        if current.startswith('>') or current.startswith('-') or current.startswith('*'):
            continue
        if '[FIGURE' in current or '[FIGURE' in next_line:
            continue
        if current.startswith('|') or next_line.startswith('|'):
            continue

        # If current line ends with a hyphen (word break)
        if current.endswith('-') and next_line[0].islower():
            word_end = current.rstrip('-').split()[-1] if current.rstrip('-').split() else ''
            word_start = next_line.split()[0] if next_line.split() else ''
            issues.append({
                'line': i + 1,
                'col': len(current),
                'category': 'broken_word',
                'description': f'Hyphenated word break: "{word_end}-" + "{word_start}"',
                'context': f'...{current[-30:]}\\n{next_line[:30]}...',
                'original': f'{word_end}-\n{word_start}',
                'proposed': f'{word_end}{word_start}',
                'confidence': 'high',
            })
    return issues


# ─── Main Detection ──────────────────────────────────────────────────────────

ALL_DETECTORS = [
    ('joined_words', detect_joined_words),
    ('duplicate_headings', detect_duplicate_headings),
    ('empty_placeholders', detect_empty_placeholders),
    ('running_headers', detect_running_headers),
    ('front_matter', detect_front_matter_noise),
    ('ocr_artifacts', detect_ocr_artifacts),
    ('broken_paragraphs', detect_broken_paragraphs),
]


def detect_all_issues(md_path):
    """Run all detectors on a markdown file. Returns structured issue list."""
    with open(md_path, 'r', encoding='utf-8') as f:
        content = f.read()
    lines = content.split('\n')

    all_issues = []
    for name, detector in ALL_DETECTORS:
        issues = detector(lines)
        all_issues.extend(issues)

    # Sort by line number
    all_issues.sort(key=lambda x: (x['line'], x['col']))
    return all_issues


def summarize_issues(issues):
    """Print a summary of detected issues."""
    by_category = {}
    by_confidence = {'high': 0, 'medium': 0, 'low': 0}
    for issue in issues:
        cat = issue['category']
        by_category[cat] = by_category.get(cat, 0) + 1
        by_confidence[issue['confidence']] += 1

    print(f"\nTotal issues detected: {len(issues)}")
    print(f"\nBy category:")
    for cat, count in sorted(by_category.items(), key=lambda x: -x[1]):
        print(f"  {cat:25s} {count}")
    print(f"\nBy confidence:")
    for conf, count in sorted(by_confidence.items()):
        print(f"  {conf:10s} {count}")


def apply_fixes(md_path, fixes_path, output_path):
    """Apply confirmed fixes from a JSON file.

    Strategy: try line-number match first, fall back to whole-file search.
    This makes fix files portable across different copies of the same text.
    """
    with open(md_path, 'r', encoding='utf-8') as f:
        content = f.read()

    with open(fixes_path, 'r', encoding='utf-8') as f:
        fixes = json.load(f)

    lines = content.split('\n')
    applied = 0
    skipped = 0
    not_found = 0

    # Sort by line number reversed so line-based edits don't shift others
    fixes_sorted = sorted(fixes, key=lambda x: (-x.get('line', 0), -x.get('col', 0)))

    for fix in fixes_sorted:
        if fix.get('status') != 'confirmed':
            skipped += 1
            continue

        original = fix.get('original', '')
        proposed = fix.get('proposed', '')

        if not original:
            not_found += 1
            continue

        # Strategy 1: Try exact line match at the recorded line number
        line_idx = fix.get('line', 1) - 1
        fixed = False

        if 0 <= line_idx < len(lines):
            if proposed == '':
                # Line deletion: only if the line contains the original
                if original in lines[line_idx] or lines[line_idx].strip() == original.strip():
                    lines[line_idx] = ''
                    fixed = True
            elif original in lines[line_idx]:
                lines[line_idx] = lines[line_idx].replace(original, proposed, 1)
                fixed = True

        # Strategy 2: Line-based match failed, try any line nearby (±3)
        if not fixed:
            for offset in range(-3, 4):
                alt_idx = line_idx + offset
                if 0 <= alt_idx < len(lines) and original in lines[alt_idx]:
                    if proposed == '':
                        lines[alt_idx] = ''
                    else:
                        lines[alt_idx] = lines[alt_idx].replace(original, proposed, 1)
                    fixed = True
                    break

        # Strategy 3: Last resort — first match anywhere in file
        if not fixed and original:
            content_joined = '\n'.join(lines)
            if original in content_joined:
                new_content = content_joined.replace(original, proposed, 1)
                lines = new_content.split('\n')
                fixed = True

        if fixed:
            applied += 1
        else:
            not_found += 1

    # Remove consecutive blank lines (from deleted lines)
    cleaned = re.sub(r'\n{3,}', '\n\n', '\n'.join(lines))

    with open(output_path, 'w', encoding='utf-8') as f:
        f.write(cleaned)

    print(f"Applied {applied}/{len(fixes)} fixes ({skipped} not confirmed, {not_found} not found) → {output_path}")


# ─── CLI ─────────────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(description="Markdown issue detector and fixer")
    parser.add_argument("command", choices=["detect", "apply", "summary"],
                        help="detect: find issues; apply: apply confirmed fixes; summary: counts only")
    parser.add_argument("input", help="Input markdown file")
    parser.add_argument("--output", "-o", help="Output file (JSON for detect, MD for apply)")
    parser.add_argument("--fixes", help="Confirmed fixes JSON (for apply command)")
    parser.add_argument("--min-confidence", choices=["low", "medium", "high"], default="low",
                        help="Minimum confidence level to include")
    args = parser.parse_args()

    if args.command == "detect":
        issues = detect_all_issues(args.input)

        # Filter by confidence
        conf_order = {'low': 0, 'medium': 1, 'high': 2}
        min_conf = conf_order[args.min_confidence]
        issues = [i for i in issues if conf_order[i['confidence']] >= min_conf]

        summarize_issues(issues)

        if args.output:
            with open(args.output, 'w', encoding='utf-8') as f:
                json.dump(issues, f, indent=2, ensure_ascii=False)
            print(f"\nIssues written to: {args.output}")
        else:
            # Print to stdout
            print(f"\n{'='*60}")
            for issue in issues:
                print(f"Line {issue['line']:4d} [{issue['confidence']:6s}] {issue['category']}")
                print(f"         {issue['description']}")
                print(f"         Context: {issue['context'][:70]}")
                if issue['proposed']:
                    print(f"         Fix: '{issue['original']}' → '{issue['proposed']}'")
                print()

    elif args.command == "summary":
        issues = detect_all_issues(args.input)
        summarize_issues(issues)

    elif args.command == "apply":
        if not args.fixes:
            print("ERROR: --fixes required for apply command")
            return
        output = args.output or args.input  # Overwrite if no output specified
        apply_fixes(args.input, args.fixes, output)


if __name__ == "__main__":
    main()
