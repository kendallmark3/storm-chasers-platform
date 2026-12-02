# Storm Chasers — Multi-Agent Enterprise AI Platform
# Usage: make help

TF      := terraform -chdir=infra/terraform
PY      ?= python3
REGION  ?= us-east-1
PROFILE ?=
REPO    ?= https://github.com/kendallmark3/mapstory
REQUEST ?= Analyze this repository for architecture quality, security risks, maintainability, and production readiness.
DEPTH   ?= standard
OUT     ?= runs
export AWS_REGION := $(REGION)
ifneq ($(PROFILE),)
export AWS_PROFILE := $(PROFILE)
TF_PROFILE := -var aws_profile=$(PROFILE)
endif

API     = $$($(TF) output -raw api_url)
API_KEY = $$($(TF) output -raw api_key)

.PHONY: help install test test-live run-local discover-models build deploy smoke assess results logs destroy up down inventory

help:            ## Show targets
	@grep -E '^[a-z-]+:.*##' $(MAKEFILE_LIST) | sed 's/:.*##/\t/'

install:         ## Install dev dependencies into the current Python (3.12 recommended)
	$(PY) -m pip install -r requirements-dev.txt

test:            ## Offline test suite (no AWS, no GitHub)
	$(PY) -m pytest

test-live:       ## Live test: real GitHub + Bedrock with your AWS dev profile
	$(PY) -m pytest -m live

run-local:       ## Run one assessment in-process (real GitHub + Bedrock); artifacts in runs/
	$(PY) -m app.cli run --repo "$(REPO)" --request "$(REQUEST)" --depth $(DEPTH)

discover-models: ## List Bedrock models for REGION, prove access with a 1-token call, write config/available-models.json
	$(PY) -m app.cli discover-models --region $(REGION) --probe

build:           ## Build build/lambda.zip (no Docker needed)
	bash scripts/build_lambda.sh

deploy: build    ## Build and deploy everything with Terraform
	$(TF) fmt -recursive
	$(TF) init -upgrade
	$(TF) apply $(TF_PROFILE) -var region=$(REGION)
	@echo "API: $(API)"

smoke:           ## Health check against the deployed API (SigV4 + API key)
	$(PY) -m app.cli health --api "$(API)" --api-key "$(API_KEY)" --region $(REGION)

assess:          ## Submit REPO to the deployed API, wait, download artifacts into OUT/
	@EID=$$($(PY) -m app.cli submit --api "$(API)" --api-key "$(API_KEY)" --region $(REGION) \
	    --repo "$(REPO)" --request "$(REQUEST)" --depth $(DEPTH) | $(PY) -c 'import json,sys;print(json.load(sys.stdin)["execution_id"])') && \
	echo "execution $$EID" && \
	$(PY) -m app.cli status --api "$(API)" --api-key "$(API_KEY)" --region $(REGION) --id $$EID --wait --download $(OUT)

results:         ## Show status / download artifacts for ID=<execution_id>
	$(PY) -m app.cli status --api "$(API)" --api-key "$(API_KEY)" --region $(REGION) --id $(ID) --download $(OUT)

logs:            ## Tail worker logs (structured JSON)
	aws logs tail /aws/lambda/storm-chasers-worker --since 1h --follow --region $(REGION)

destroy: build   ## Remove all deployed resources (bucket contents included)
	$(TF) destroy $(TF_PROFILE) -var region=$(REGION)

up: deploy       ## Start the platform on AWS (same as deploy)

down: destroy    ## Shut the platform down on AWS (same as destroy), then list anything left
	@$(MAKE) --no-print-directory inventory

inventory:       ## List AWS resources still tagged Project=storm-chasers-platform (empty = fully shut down)
	@aws resourcegroupstaggingapi get-resources --region $(REGION) \
	  --tag-filters Key=Project,Values=storm-chasers-platform \
	  --query 'ResourceTagMappingList[].ResourceARN' --output text | tr '\t' '\n' | sed '/^$$/d' > /tmp/storm-inventory.txt; \
	if [ -s /tmp/storm-inventory.txt ]; then echo "Still running:"; cat /tmp/storm-inventory.txt; \
	else echo "Nothing tagged Project=storm-chasers-platform in $(REGION). Shut down."; fi
