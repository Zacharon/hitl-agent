PYTHON ?= python

.PHONY: demo test

demo:
	$(PYTHON) demo.py

test:
	$(PYTHON) -m unittest discover -s tests -t .
