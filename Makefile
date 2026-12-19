# Casebook developer commands. Run `make help` for the list.

TAILWIND := ./bin/tailwindcss
CSS_IN := casebook/static/src/input.css
CSS_OUT := casebook/static/css/app.css
HTMX_VERSION := 2.0.4
HTMX := casebook/static/js/htmx.min.js
PRELOAD_VERSION := 2.1.2
PRELOAD := casebook/static/js/htmx-ext-preload.js

UNAME_S := $(shell uname -s)
UNAME_M := $(shell uname -m)
ifeq ($(UNAME_S),Darwin)
  TW_OS := macos
else
  TW_OS := linux
endif
ifneq (,$(filter $(UNAME_M),arm64 aarch64))
  TW_ARCH := arm64
else
  TW_ARCH := x64
endif

.PHONY: help setup css css-watch seed test reset-db

help:
	@echo "setup      download the Tailwind CLI, htmx and its preload extension"
	@echo "css        build casebook/static/css/app.css once"
	@echo "css-watch  rebuild CSS on template changes"
	@echo "seed       create the admin and student logins"
	@echo "test       run the test suite"
	@echo "reset-db   delete the SQLite databases in data/"

setup: $(TAILWIND) $(HTMX) $(PRELOAD)

$(TAILWIND):
	mkdir -p bin
	curl -sSLo $(TAILWIND) https://github.com/tailwindlabs/tailwindcss/releases/latest/download/tailwindcss-$(TW_OS)-$(TW_ARCH)
	chmod +x $(TAILWIND)

$(HTMX):
	curl -sSLo $(HTMX) https://unpkg.com/htmx.org@$(HTMX_VERSION)/dist/htmx.min.js

$(PRELOAD):
	curl -sSLo $(PRELOAD) https://unpkg.com/htmx-ext-preload@$(PRELOAD_VERSION)/preload.js

css: $(TAILWIND)
	$(TAILWIND) -i $(CSS_IN) -o $(CSS_OUT) --minify

css-watch: $(TAILWIND)
	$(TAILWIND) -i $(CSS_IN) -o $(CSS_OUT) --watch

seed:
	uv run python -m casebook.seed

test:
	uv run pytest

reset-db:
	rm -f data/*.sqlite data/*.sqlite-wal data/*.sqlite-shm
	rm -rf data/uploads/answers
