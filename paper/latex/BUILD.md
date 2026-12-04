Run in this folder (`paper/latex/`) with BasicTeX 2026 (`/Library/TeX/texbin` on `PATH`); the output is `main.pdf`:
`pdflatex -interaction=nonstopmode main.tex && bibtex main && pdflatex -interaction=nonstopmode main.tex && pdflatex -interaction=nonstopmode main.tex`
