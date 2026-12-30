PYTHON ?= .venv/bin/python
RUFF ?= .venv/bin/ruff
ASTRBOT_PYTHON ?= .lab/venv/bin/python
LINT_PATHS := custom_components examples tests lab tools astrbot_plugin_automaa automaa_watch codex_plugin

.PHONY: check test core test-card demo lint dist preview preview-stop test-https astrbot test-astrbot watch watch-demo test-webhook notify-demo

core:
	$(PYTHON) -I -S -B -m unittest discover -s tests -v

# A clean checkout only needs Python and Node. Keep HA and AstrBot tests opt-in.
check: PYTHON = python3
check: core test-card test-reminders test-command-card release

.PHONY: codex codex-files test-codex-host codex-preview
codex:
	python3 -I -S -B tools/build_codex.py

codex-files:
	python3 -I -S -B tools/build_codex.py --source files

codex-preview:
	python3 -I -S -B lab/codex_preview.py

test-codex-host:
	python3 -I -S -B tests/codex_host.py

.PHONY: codex-notices-demo test-codex-turns test-codex-notices
codex-notices-demo:
	python3 -I -S -B lab/codex_notices.py

test-codex-turns:
	python3 -I -S -B tests/codex_turns.py

test-codex-notices: astrbot watch
	$(ASTRBOT_PYTHON) -I -B tests/codex_delivery.py "$(PYTHON)"

.PHONY: release prerelease download
release:
	python3 -I -S -B tools/release.py build

prerelease:
	python3 -I -S -B tools/release.py prerelease

download:
	python3 -I -S -B tools/release.py download

test-card:
	node --test tests/card.test.mjs

test: core test-card
	$(PYTHON) -I tests/ha_offline.py -v

test-https: astrbot
	$(PYTHON) -I tests/https_loopback.py -v
	$(PYTHON) -I -B tests/astrbot_https.py -v

demo:
	python3 -I -S -B examples/astrbot_preview.py

lint:
	$(RUFF) check $(LINT_PATHS)
	$(RUFF) format --check $(LINT_PATHS)

astrbot:
	python3 -I -S -B tools/build_astrbot.py

notify-demo: astrbot watch
	$(ASTRBOT_PYTHON) -I -B tools/onebot_lab.py --notify

test-astrbot: astrbot watch
	$(ASTRBOT_PYTHON) -I -B tools/onebot_lab.py
	$(ASTRBOT_PYTHON) -I -B tests/notify_https.py -v

.PHONY: test-astrbot-menu test-astrbot-delivery test-astrbot-dashboard
test-astrbot-menu: astrbot
	$(ASTRBOT_PYTHON) -I -B tests/astrbot_menu_loopback.py

.PHONY: test-astrbot-quiet
test-astrbot-quiet: astrbot watch
	$(ASTRBOT_PYTHON) -I -B tests/quiet_loopback.py

test-astrbot-delivery: astrbot watch
	$(ASTRBOT_PYTHON) -I -B tests/astrbot_delivery_loopback.py

test-astrbot-dashboard: astrbot
	$(ASTRBOT_PYTHON) -I -B tests/astrbot_dashboard.py

.PHONY: test-stack test-insights ha-zip test-hacs
test-insights: astrbot watch ha-zip
	$(ASTRBOT_PYTHON) -I -B tests/insights_loopback.py "$(PYTHON)"

test-stack: astrbot watch ha-zip
	$(ASTRBOT_PYTHON) -I -B tests/stack_loopback.py "$(PYTHON)"

.PHONY: test-retry test-daily
.PHONY: test-quiet-state test-quiet-restart
test-quiet-restart:
	$(PYTHON) -I -S -B tests/quiet_restart.py

test-quiet-state:
	$(PYTHON) -I -S -B tests/quiet_stress.py

test-retry:
	python3 -I -S -B tests/retry_stress.py -v

test-daily:
	python3 -I -S -B tests/daily_stress.py -v

watch:
	python3 -I -S -B tools/build_watch.py

watch-demo: watch
	python3 -I -S -B dist/automaa-watch.pyz demo

test-webhook: watch
	$(PYTHON) -I -B tests/webhook_loopback.py -v

.PHONY: test-ecosystem
test-ecosystem: astrbot watch
	$(PYTHON) -I -B tests/ecosystem_loopback.py -v

.PHONY: command-card test-command-card test-command-routing
command-card:
	python3 -I -S -B lab/pocket.py

test-command-card: command-card
	node --test tests/pocket.test.mjs

test-command-routing: command-card astrbot watch
	node tests/pocket_routing.mjs "$(ASTRBOT_PYTHON)"

.PHONY: ecosystem-demo diagnostics-demo reminders-demo test-reminders
diagnostics-demo: astrbot
	python3 -I -S -B lab/diagnostics_preview.py

reminders-demo: astrbot
	python3 -I -S -B lab/reminders_preview.py

test-reminders: reminders-demo diagnostics-demo
	node --test tests/reminders.test.mjs

ecosystem-demo: astrbot reminders-demo
	$(PYTHON) -I -B lab/export.py
	$(PYTHON) -I -B tests/preview_offline.py

ha-zip:
	python3 -I -S -B tools/release.py build-ha

test-hacs: ha-zip
	$(PYTHON) -I -B tests/hacs_offline.py "$(HACS_ZIP)"

.PHONY: monitor-demo test-monitor-calendar test-monitor-cadence test-schedule-delivery
.PHONY: report-demo
report-demo: ha-zip astrbot
	$(PYTHON) -I -B lab/report_preview.py
	$(PYTHON) -I -B tests/report_preview_offline.py

test-schedule-delivery: ha-zip astrbot watch
	$(PYTHON) -I -B tests/schedule_delivery.py

test-monitor-calendar:
	$(PYTHON) -I -S -B tests/monitor_stress.py

test-monitor-cadence: ha-zip
	$(PYTHON) -I -B tests/monitor_cadence.py

monitor-demo: ha-zip astrbot
	$(PYTHON) -I -B lab/monitor_preview.py
	$(PYTHON) -I -B tests/monitor_preview_offline.py

dist: lint test astrbot watch test-reminders test-command-card ha-zip monitor-demo report-demo
	$(PYTHON) -I -m pip --disable-pip-version-check --no-cache-dir wheel --no-index --no-deps --no-build-isolation --wheel-dir dist .
	$(PYTHON) -I -S -B tests/wheel_offline.py
	$(PYTHON) -I tests/ha_offline.py --archive -v
	$(PYTHON) -I -B lab/export.py --archive
	$(PYTHON) -I -B tests/preview_offline.py

preview:
	$(PYTHON) -I lab/manage.py start

preview-stop:
	$(PYTHON) -I lab/manage.py stop

# Explicit opt-in only. These targets manage the isolated macOS simulator.
.PHONY: resident-install resident-start resident-stop resident-status resident-check resident-soak
resident-install: astrbot watch
	$(ASTRBOT_PYTHON) -I -B lab/resident/resident.py install

resident-start resident-stop resident-status resident-check:
	python3 -I -S -B lab/resident/resident.py $(patsubst resident-%,%,$@)

resident-soak:
	"$(HOME)/Library/Application Support/AutoMAA-Local-Lab/venv/bin/python" -I -B -u lab/resident/soak.py --run
