.PHONY: deploy status update scale destroy test

deploy:
	./deploy.sh deploy

status:
	./deploy.sh status

update:
	./deploy.sh update

scale:
	WORKERS=$(WORKERS) ./deploy.sh scale

destroy:
	./deploy.sh destroy

test:
	pytest -m "not integration"
