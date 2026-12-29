# arXiv LaTeX Source (`persona-org` Technical Report v1.1)

This directory contains a self-contained, standard TeX Live / arXiv-compatible LaTeX package with native TikZ vector figures (zero external `.sty` files or image dependencies).

## Local Build
```bash
pdflatex main.tex
bibtex main
pdflatex main.tex
pdflatex main.tex
```

## arXiv / Overleaf Upload
Zip `main.tex` and `references.bib` (or upload both files directly to Overleaf / arXiv submission); compile with `pdfLaTeX`.
