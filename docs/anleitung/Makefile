MAIN := main.tex
LATEXMK := latexmk
PYTHON := python3
BUILD_SCRIPT := ../../devtools/build_anleitung.py

.PHONY: pdf clean cleanall

pdf:
	$(PYTHON) $(BUILD_SCRIPT)

clean:
	$(LATEXMK) -c $(MAIN)
	rm -rf .build

cleanall:
	$(LATEXMK) -C $(MAIN)
	rm -rf .build ausgaben
