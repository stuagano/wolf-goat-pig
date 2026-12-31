# Wolf Goat Pig — common agent/developer targets

.PHONY: verify verify-skip-e2e caps-status caps-doctor

verify:
	./scripts/verify

verify-skip-e2e:
	./scripts/verify --skip-e2e

caps-status:
	PYTHONPATH=.ctk python3 -m caps status

caps-doctor:
	PYTHONPATH=.ctk python3 -m caps doctor --settings .claude/settings.json
