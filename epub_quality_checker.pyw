# -*- coding: utf-8 -*-
"""EPUB quality checker.  pip install beautifulsoup4 pillow pyspellchecker"""
import csv, html, io, os, posixpath, re, unicodedata, zipfile
import tkinter as tk
import xml.etree.ElementTree as ET
from collections import Counter
from tkinter import ttk, filedialog, messagebox
from urllib.parse import unquote
from bs4 import BeautifulSoup
try:
    from PIL import Image
except ImportError:
    Image = None
try:
    from spellchecker import SpellChecker
except ImportError:
    SpellChecker = None

CATEGORIES = {"meta": "Metadata", "cover": "Cover", "format": "Formatting", "table": "Tables",
              "dup": "Duplicated Text", "nav": "Links & TOC", "image": "Images",
              "typo": "Junk & Typos", "missing": "Missing Content"}

# code: (category, level, message)
RULES = {
    "INFO": ("info", "Info", "Files scanned"),
    "PACKAGE": ("meta", "Warning", "Non-standard package: container.xml is missing"),
    "LANG": ("meta", "Error", "Language missing or does not match the text"),
    "TITLE": ("meta", "Error", "Title missing or has bad characters"),
    "NO-AUTHOR": ("meta", "Error", "No author in metadata"),
    "DUP-AUTHOR": ("meta", "Error", "Author listed twice"),
    "AUTHOR-CHARS": ("meta", "Error", "Bad characters in author name"),
    "AUTHOR-ORDER": ("meta", "Warning", "Author written as 'Last, First'"),
    "NO-COVER": ("cover", "Error", "No cover image declared"),
    "ALIGN": ("format", "Warning", "Body text alignment is hard-coded"),
    "TYPED-BULLET": ("format", "Warning", "Bullet typed as text instead of a list"),
    "BG-COLOR": ("format", "Warning", "Background colour is hard-coded"),
    "TEXT-COLOR": ("format", "Warning", "Text colour is hard-coded"),
    "LINE-HEIGHT": ("format", "Warning", "Line height uses fixed units"),
    "BURIED-HEADING": ("format", "Warning", "Chapter heading inside a paragraph"),
    "FONT-FAMILY": ("format", "Warning", "Body font family is hard-coded"),
    "FONT-SIZE": ("format", "Warning", "Font size uses fixed units"),
    "JUNK-CHARS": ("typo", "Error", "Unreadable or junk characters"),
    "SPELLING": ("typo", "Warning", "Possible misspelling"),
    "REPEAT-WORD": ("typo", "Warning", "Repeated word"),
    "ACCENT": ("typo", "Warning", "Possible missing accent"),
    "FILLER": ("typo", "Error", "Lorem ipsum / filler text"),
    "TABLE-BREAKS": ("table", "Warning", "Line breaks used inside a table"),
    "TABLE-TEXT": ("table", "Warning", "Long text placed in a table"),
    "DUP-SAME-FILE": ("dup", "Warning", "Paragraph repeated in one file"),
    "DUP-ACROSS": ("dup", "Warning", "Text repeated across files"),
    "BROKEN-LINK": ("nav", "Error", "Broken internal link"),
    "NO-TOC": ("nav", "Error", "No NCX / nav table of contents"),
    "TOC-TARGET": ("nav", "Error", "TOC entry points to a missing target"),
    "TOC-DUP": ("nav", "Warning", "Duplicated TOC entry"),
    "LOW-RES": ("image", "Warning", "Low-resolution image"),
    "IMAGE-FORMAT": ("image", "Warning", "Unsupported format or corrupt image"),
    "NO-IMAGE-FILE": ("missing", "Error", "Referenced image is missing"),
}
MAX_ROWS = 25  # busier checks are summarised in one row
SPELL_MAX_REPEATS = 5  # frequent unknown words are usually intentional

JUNK = re.compile("[\ufffd\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\ue000-\uf8ff]|Ã[\x80-\xbf]|â€|Ø[§¨©ª]|Ù[„…†‡ˆ]")
REPEAT = re.compile(r"\b([^\W\d_]{2,})\s+\1\b", re.I)
BLOCKS = ["p", "li", "h1", "h2", "h3", "h4", "h5", "h6", "td", "div", "blockquote"]


def resolve(base, href):
    path, _, frag = href.partition("#")
    if path:
        path = posixpath.normpath(posixpath.join(posixpath.dirname(base), unquote(path)))
    else:
        path = base
    return path, unquote(frag)


def es_inflected(word, sp):
    stems = [word, re.sub(r"(?<=r)(me|te|se|lo|la|le|nos|los|las|les)$", "", word)]
    stems += [word[:-n] for n, end in ((1, "s"), (2, "es")) if word.endswith(end)]
    stems += [x[:-1] + "o" for x in stems if x.endswith("a")]
    for x in list(stems):
        m = re.match(r"(.{2,}?)(ado|ada|ido|ida|ando|iendo|aba|an|en|as|es|o|a|e)s?$", x)
        if m:
            stems += [m[1] + end for end in ("ar", "er", "ir")]
    return any(sp[x] for x in stems)


def check_epub(epub_path):
    found = []
    add = lambda code, where: found.append((code, where))
    with zipfile.ZipFile(epub_path) as zf:
        names = set(zf.namelist())
        if "META-INF/container.xml" in names:
            container = ET.fromstring(zf.read("META-INF/container.xml"))
            opf_path = container.find(".//{*}rootfile").attrib["full-path"]
        else:  # non-standard package: locate the OPF ourselves
            opfs = sorted((n for n in names if n.lower().endswith(".opf") and "__MACOSX" not in n), key=len)
            if not opfs:
                raise ValueError(f"Not a standard EPUB: no container.xml and no .opf file. "
                                 f"Archive has {len(names)} entries, e.g. {', '.join(sorted(names)[:10])}")
            opf_path = opfs[0]
            add("PACKAGE", f"OPF used directly: {opf_path}")
        opf = ET.fromstring(zf.read(opf_path))
        manifest = {}
        for it in opf.findall(".//{*}manifest/{*}item"):
            manifest[it.get("id")] = (resolve(opf_path, it.get("href", ""))[0],
                                      it.get("media-type", ""), it.get("properties", "").split())

        # ---- Metadata & cover ----
        dc = lambda tag: [(e.text or "").strip() for e in opf.iter() if e.tag.split("}")[-1].lower() == tag]
        title, authors = " ".join(dc("title")).strip(), [a for a in dc("creator") + dc("contributor") if a]
        lang = (dc("language") or [""])[0].lower()
        if not title or JUNK.search(title):
            add("TITLE", title or "(empty)")
        if not authors:
            add("NO-AUTHOR", "OPF")
        for name, n in Counter(dc("creator")).items():
            if n > 1:
                add("DUP-AUTHOR", name)
        for name in dc("creator"):
            if "," in name:
                add("AUTHOR-ORDER", name)
        for name in authors:
            if JUNK.search(name):
                add("AUTHOR-CHARS", name)
        cover_ids = [m.get("content") for m in opf.iter() if m.tag.split("}")[-1] == "meta" and m.get("name") == "cover"]
        if not (any("cover-image" in v[2] for v in manifest.values()) or any(i in manifest for i in cover_ids)):
            add("NO-COVER", "OPF")

        # ---- Also pick up files the OPF does not list (or mistypes) ----
        types = {".html": "text/html", ".htm": "text/html", ".xhtml": "application/xhtml+xml",
                 ".css": "text/css", ".ncx": "application/x-dtbncx+xml", ".svg": "image/svg+xml",
                 **{e: "image/" + e[1:] for e in (".jpg", ".jpeg", ".png", ".gif", ".bmp", ".tif", ".tiff", ".webp")}}
        known = {v[0]: k for k, v in manifest.items()}
        for n in sorted(names):
            t = types.get(os.path.splitext(n)[1].lower())
            if t and "__MACOSX" not in n:
                key = known.get(n, n)
                manifest[key] = (n, t, manifest[key][2] if key in manifest else [])

        # ---- Documents ----
        order = [r.get("idref") for r in opf.findall(".//{*}spine/{*}itemref")]
        ids_order = order + [i for i in manifest if i not in order]
        docs, ids = {}, {}
        for i in ids_order:
            if i in manifest and manifest[i][1] in ("application/xhtml+xml", "text/html"):
                path = manifest[i][0]
                if path in names:
                    docs[path] = BeautifulSoup(re.sub(rb"(?i)(?=<p[\s/>])", b"</p>", zf.read(path)), "html.parser")
                    ids[path] = {t.get("id") or t.get("name") for t in docs[path].find_all(True)}

        def bad_link(base, href):
            path, frag = resolve(base, href)
            return path not in names or bool(frag and path in ids and frag not in ids[path])

        seen, classes, styles, words = {}, Counter(), [], {}
        freq = Counter()
        p_total, arabic, latin = 0, 0, 0
        nav_docs = {v[0] for v in manifest.values() if "nav" in v[2]}
        for path, soup in docs.items():
            name = posixpath.basename(path)
            styles += [s.get_text() for s in soup.find_all("style")]
            body = soup.body or soup
            if body.name == "body":
                styles.append("body{%s}" % body.get("style", ""))
            for p in soup.find_all(["p", "div"]):
                p_total += 1
                classes.update(p.get("class", []))
            for block in body.find_all(BLOCKS):
                if block.find(BLOCKS):
                    continue
                text = " ".join(block.get_text().split())
                if not text:
                    continue
                arabic += len(re.findall("[\u0621-\u064a]", text))
                latin += len(re.findall("[A-Za-z]", text))
                where = f"{name} → {text[:70]}"
                # spelling: skip formatted and quoted text
                plain = "".join(t for t in block.find_all(string=True)
                                if not t.find_parent(["b", "i", "em", "strong", "u"]))
                plain = unicodedata.normalize("NFC", plain.replace("\xad", ""))
                plain = re.sub(r'“[^”]*”|"[^"]*"|«[^»]*»', " ", plain)
                for sent in re.split(r"(?<=[.!?])\s+", " ".join(plain.split())):
                    found_words = re.findall(r"(?<![\w’'-])[^\W\d_]{3,}(?![\w’'-])", sent)
                    freq.update(w.lower() for w in found_words)
                    if found_words:
                        words.setdefault(tuple(found_words), f"{name} → {sent[:70]}")
                if re.search(r"(?i)\b(lorem ipsum|consectetue?r|ipsum dolor|maecenas ipsum)\b", text):
                    add("FILLER", where)
                for m in re.finditer(r"(?<=[.!?] )(Cap[ií]tulo|Chapter) \w+", text):
                    add("BURIED-HEADING", f"{name} → {m.group(0)}")
                if JUNK.search(text):
                    add("JUNK-CHARS", where)
                for m in REPEAT.finditer(text):
                    if m.group(1).lower() not in ("had", "that"):
                        add("REPEAT-WORD", f"{name} → {m.group(0)}")
                if block.name == "p" and text[0] in "•●▪◦‣":
                    add("TYPED-BULLET", where)
                if len(text) > 80 and path not in nav_docs:
                    seen.setdefault(text, []).append(name)
            for table in soup.find_all("table"):
                if table.find("br"):
                    add("TABLE-BREAKS", name)
                if any(len(c.get_text(strip=True)) > 400 for c in table.find_all("td")):
                    add("TABLE-TEXT", name)
            for img in soup.find_all(["img", "image"]):
                src = img.get("src") or img.get("xlink:href") or img.get("href")
                if src and not re.match(r"(?i)(data|https?):", src) and resolve(path, src)[0] not in names:
                    add("NO-IMAGE-FILE", f"{name} → {src}")
            if path not in nav_docs:
                for a in soup.find_all("a", href=True):
                    if not re.match(r"(?i)[a-z][a-z0-9+.-]*:", a["href"]) and bad_link(path, a["href"]):
                        add("BROKEN-LINK", f"{name} → {a['href']}")
        spell = "Spell check: off (language not supported)"
        if not SpellChecker:
            spell = "Spell check: off (pip install pyspellchecker)"
        elif lang[:2] in ("en", "es", "fr", "pt", "de", "it"):
            sp = SpellChecker(language=lang[:2])
            unknown = sp.unknown({w.lower() for sent in words for w in sent})
            if lang[:2] == "es":  # dictionary lacks many plurals/verb forms
                unknown = {w for w in unknown if not es_inflected(w, sp)}
            singles = {}
            for sent, where in words.items():
                if sum(w.lower() in unknown for w in sent) > len(sent) * 0.4:
                    continue  # another language / filler text
                for w in sent:
                    singles.setdefault(w.lower(), [0, where, w.islower()])[0] += 1
            for w, (count, where, lower) in sorted(singles.items()):
                better = ""
                if lang[:2] == "es":  # accented form is far more common
                    forms = [w[:i] + dict(zip("aeioun", "áéíóúñ"))[c] + w[i + 1:]
                             for i, c in enumerate(w) if c in "aeioun"]
                    best = max(forms, key=lambda f: sp[f], default="")
                    if best and sp[best] > 20 * sp[w] and sp[best] > 100:
                        better = best
                if better:
                    found.extend([("ACCENT", f"{w} → {better}")] * freq[w])
                elif lower and w in unknown and count <= SPELL_MAX_REPEATS:
                    add("SPELLING", f"{w} → {where}")
            spell = f"Spell check: {lang[:2]}"
        for text, where in seen.items():
            if len(where) > 1:
                add("DUP-SAME-FILE" if len(set(where)) == 1 else "DUP-ACROSS", f"{len(where)}x in {', '.join(sorted(set(where)))} → {text[:70]}")

        rtl = lang[:2] in ("ar", "fa", "ur", "he")
        if not lang or (arabic > latin and not rtl) or (latin > arabic and lang[:2] == "ar"):
            add("LANG", f"declared language: {lang or '(empty)'}")

        # ---- CSS (only rules that hit body text) ----
        targets = {"html", "body", "p"}
        for c, n in classes.items():
            if n > p_total * 0.3:
                targets |= {"." + c, "p." + c, "div." + c}
        for soup in docs.values():
            for c in (soup.body.get("class", []) if soup.body else []):
                targets |= {"." + c, "body." + c}
        sheets = [("inline <style>", s) for s in styles]
        sheets += [(posixpath.basename(v[0]), zf.read(v[0]).decode("utf-8", "replace"))
                   for v in manifest.values() if v[1] == "text/css" and v[0] in names]
        for sheet, css in sheets:
            css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
            for selector, block in re.findall(r"([^{}]+)\{([^{}]*)\}", css):
                parts = [s.split() for s in selector.split(",")]
                if not any(s and re.split(r"[:\[#]", s[-1])[0] in targets for s in parts):
                    continue
                for decl in block.split(";"):
                    prop, _, val = decl.partition(":")
                    prop, val = prop.strip().lower(), val.replace("!important", "").strip().lower()
                    where = f"{sheet} → {selector.strip()[:30]} {{{prop}: {val}}}"
                    if not val or val in ("inherit", "initial", "transparent", "none"):
                        continue
                    fixed = re.search(r"\d(px|pt)$", val)
                    if prop == "text-align" and (val == "center" or (val == "right" and not rtl)):
                        add("ALIGN", where)
                    elif prop in ("background", "background-color"):
                        add("BG-COLOR", where)
                    elif prop == "color":
                        add("TEXT-COLOR", where)
                    elif prop == "line-height" and fixed:
                        add("LINE-HEIGHT", where)
                    elif prop == "font-size" and fixed:
                        add("FONT-SIZE", where)
                    elif prop == "font-family":
                        add("FONT-FAMILY", where)

        # ---- TOC (NCX and nav are checked separately) ----
        tocs = []
        for path, mtype, props in manifest.values():
            if mtype == "application/x-dtbncx+xml" and path in names:
                points = ET.fromstring(zf.read(path)).findall(".//{*}navPoint")
                tocs.append((path, [p.find("{*}content").get("src", "") for p in points
                                    if p.find("{*}content") is not None]))
            elif "nav" in props and path in docs:
                for nav in docs[path].find_all("nav"):
                    if "toc" in nav.get("epub:type", ""):
                        tocs.append((path, [a["href"] for a in nav.find_all("a", href=True)]))
        if not any(links for _, links in tocs):
            add("NO-TOC", "book")
        for path, links in tocs:
            for href, n in Counter(links).items():
                where = f"{posixpath.basename(path)} → {href}"
                if bad_link(path, href):
                    add("TOC-TARGET", where)
                if n > 1:
                    add("TOC-DUP", where)

        for ref in opf.findall(".//{*}guide/{*}reference"):
            if bad_link(opf_path, ref.get("href", "")):
                add("BROKEN-LINK", f"OPF guide → {ref.get('href')}")

        # ---- Images ----
        for path, mtype, _ in manifest.values():
            if not mtype.startswith("image/") or path not in names:
                continue
            ext = os.path.splitext(path)[1].lower()
            if ext not in (".jpg", ".jpeg", ".png", ".gif", ".svg"):
                add("IMAGE-FORMAT", path)
            elif Image and ext != ".svg":
                try:
                    with Image.open(io.BytesIO(zf.read(path))) as im:
                        if 50 < max(im.size) < 300:
                            add("LOW-RES", f"{path} ({im.width}x{im.height})")
                except Exception as e:
                    add("IMAGE-FORMAT", f"{path}: {e}")

    exts = Counter(os.path.splitext(n)[1].lower() or "(none)" for n in names)
    add("INFO", f"Read {len(docs)} HTML file(s). {spell}. Archive: " + ", ".join(f"{e} x{n}" for e, n in exts.most_common(8)))

    by_code = {}
    for (code, where), n in Counter(found).items():
        by_code.setdefault(code, []).append((where, n))
    results = []
    for code, items in by_code.items():
        if len(items) > MAX_ROWS:
            results.append((code, sum(n for _, n in items), " | ".join(w for w, _ in items[:5])))
        else:
            results += [(code, n, where) for where, n in items]
    return results


COLUMNS = ("File", "Check", "Type", "Level", "Count", "Issue", "Location")


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("EPUB Quality Checker")
        self.geometry("1150x650")
        self.files, self.cache, self.rows, self.buttons = [], {}, [], {}
        top = ttk.Frame(self, padding=5)
        top.pack(fill="x")
        for text, cmd in (("Add Files", self.add_files), ("Add Folder", self.add_folder),
                          ("Remove Selected", self.remove), ("Clear Results", self.clear),
                          ("Export Report", self.export)):
            ttk.Button(top, text=text, command=cmd).pack(side="left", padx=3)
        self.listbox = tk.Listbox(self, height=6, selectmode="extended", exportselection=False)
        self.listbox.pack(fill="x", padx=8)
        bar = ttk.Frame(self, padding=5)
        bar.pack(fill="x")
        for i, (key, label) in enumerate([("all", "Check All"), *CATEGORIES.items()]):
            self.buttons[key] = ttk.Button(bar, text=label, command=lambda k=key: self.run(k))
            self.buttons[key].grid(row=i // 5, column=i % 5, sticky="ew", padx=2, pady=2)
            bar.columnconfigure(i % 5, weight=1)
        self.status = ttk.Label(self, text="Add EPUB files, then choose a check")
        self.status.pack(side="bottom", fill="x", padx=8, pady=4)
        self.total = ttk.Label(self, text="Total errors: 0", font=("Segoe UI", 12, "bold"))
        self.total.pack(side="bottom", anchor="w", padx=8)
        frame = ttk.Frame(self)
        frame.pack(fill="both", expand=True, padx=8)
        self.tree = ttk.Treeview(frame, columns=COLUMNS, show="headings")
        for col, width in zip(COLUMNS, (160, 120, 100, 90, 45, 300, 380)):
            self.tree.heading(col, text=col)
            self.tree.column(col, width=width, stretch=col in ("Issue", "Location"))
        scroll = ttk.Scrollbar(frame, command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.tree.pack(fill="both", expand=True)
        self.tree.bind("<Double-1>", self.details)

    def add(self, paths):
        paths = list(paths)
        if not paths:
            return
        for p in paths:
            if p not in self.files:
                self.files.append(p)
                self.listbox.insert("end", p)
        # drop the old results and select only what was just added
        self.clear()
        self.listbox.selection_clear(0, "end")
        for p in paths:
            self.listbox.selection_set(self.files.index(p))
        self.listbox.see(self.files.index(paths[0]))

    def clear(self):
        self.tree.delete(*self.tree.get_children())
        self.rows = []
        for key, label in CATEGORIES.items():
            self.buttons[key].config(text=label)
        self.total.config(text="Total errors: 0")
        self.status.config(text="Results cleared. Choose a check")

    def add_files(self):
        self.add(filedialog.askopenfilenames(filetypes=[("EPUB", "*.epub")]))

    def add_folder(self):
        folder = filedialog.askdirectory()
        if folder:
            self.add(os.path.join(r, f) for r, _, fs in os.walk(folder)
                     for f in fs if f.lower().endswith(".epub"))

    def remove(self):
        picked = self.listbox.curselection() or range(len(self.files))
        for i in reversed(list(picked)):
            self.listbox.delete(i)
            del self.files[i]
        self.clear()

    def run(self, category):
        picked = [self.files[i] for i in self.listbox.curselection()] or self.files
        if not picked:
            return messagebox.showinfo("Notice", "Add an EPUB file first")
        self.tree.delete(*self.tree.get_children())
        self.rows, counts, instances = [], Counter(), 0
        for n, path in enumerate(picked, 1):
            self.status.config(text=f"Checking {n}/{len(picked)} ...")
            self.update_idletasks()
            name = os.path.basename(path)
            try:
                key = (path, os.path.getmtime(path))
                if key not in self.cache or category == "all":
                    self.cache[key] = check_epub(path)
            except Exception as e:
                self.rows.append((name, "-", "Error", "Error", 1, "Could not process file", str(e)))
                continue
            for code, count, where in self.cache[key]:
                cat, severity, message = RULES[code]
                counts[cat] += 1
                instances += count if code != "INFO" else 0
                if category in ("all", cat) or cat == "info":
                    self.rows.append((name, code, CATEGORIES.get(cat, "Info"), severity, count, message, where))
        for row in self.rows:
            self.tree.insert("", "end", values=row)
        for key, label in CATEGORIES.items():
            self.buttons[key].config(text=f"{label} ({counts[key]})")
        errors = sum(counts[k] for k in CATEGORIES)
        self.total.config(text=f"Total errors: {errors}    |    Total instances: {instances}")
        self.status.config(text=f"Checked {len(picked)} file(s). Results shown: {len(self.rows)}")

    def details(self, event):
        item = self.tree.identify_row(event.y)
        if item:
            row = self.rows[self.tree.index(item)]
            messagebox.showinfo(row[1], "\n\n".join(map(str, (row[0], row[5], row[6]))))

    def export(self):
        if not self.rows:
            return messagebox.showinfo("Notice", "There are no results to export")
        out = filedialog.asksaveasfilename(defaultextension=".html",
                                           filetypes=[("HTML", "*.html"), ("Excel CSV", "*.csv")])
        if not out:
            return
        try:
            if out.lower().endswith(".csv"):
                with open(out, "w", newline="", encoding="utf-8-sig") as f:
                    safe = lambda v: "'" + v if str(v).startswith(("=", "+", "-", "@")) else v
                    csv.writer(f).writerows([COLUMNS] + [[safe(v) for v in r] for r in self.rows])
            else:
                line = lambda cells, tag: "<tr>" + "".join(
                    f"<{tag} dir='auto'>{html.escape(str(c))}</{tag}>" for c in cells) + "</tr>"
                with open(out, "w", encoding="utf-8") as f:
                    f.write("<meta charset='utf-8'><title>EPUB QA Report</title><h1>EPUB QA Report</h1>"
                            "<table border='1' cellpadding='5'>" + line(COLUMNS, "th")
                            + "".join(line(r, "td") for r in self.rows) + "</table>")
            self.status.config(text=f"Report saved: {out}")
        except OSError as e:
            messagebox.showerror("Error", str(e))


if __name__ == "__main__":
    App().mainloop()
