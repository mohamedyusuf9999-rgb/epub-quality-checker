# EPUB Quality Checker

A desktop tool that runs rule-based quality checks on EPUB files (metadata, cover, formatting, tables, duplicated text, links/TOC, images, typos, missing content).

> Built with the help of **Claude** (Sonnet 5.6), starting from an original script by the repository owner.

## Install and run
    pip install -r requirements.txt
    python epub_quality_checker3.pyw
On Windows you can also double-click the `.pyw` file.

## Usage
Add files or a folder, then choose **Check All** or a single category. Results can be exported to HTML or CSV.

## Limitations
- Results marked *verify* are heuristic and need manual review.
- Spell check covers en, es, fr, de, it, pt only; Spanish is noisy.
- Visual layout checks are still manual.
