"""Deploy the receipt-review agent to Google Cloud Agent Runtime."""

import argparse

from enterprise_agent.agent import build_agent, cloud_run_origin


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", required=True)
    parser.add_argument("--region", required=True)
    parser.add_argument("--staging-bucket", required=True, help="Existing gs:// bucket")
    parser.add_argument("--runtime-service-account", required=True)
    parser.add_argument("--dock-url", required=True, help="Cloud Run service URL")
    parser.add_argument("--model", default="gemini-3.5-flash-lite")
    parser.add_argument(
        "--model-location", default="global", help="Vertex AI model endpoint location"
    )
    args = parser.parse_args()
    try:
        origin = cloud_run_origin(args.dock_url)
    except ValueError as exc:
        parser.error(str(exc))
    if not args.staging_bucket.startswith("gs://"):
        parser.error("--staging-bucket must be an existing gs:// bucket")

    import agentplatform
    from agentplatform.frameworks.adk import AdkApp

    with open("enterprise_agent/requirements.txt", encoding="utf-8") as source:
        requirements = source.read().splitlines()
    agentplatform.init(project=args.project, location=args.region)
    client = agentplatform.Client(project=args.project, location=args.region)
    runtime = client.runtimes.create(
        agent=AdkApp(agent=build_agent(args.model, model_location=args.model_location)),
        config={
            "display_name": "VaaniSetu Receipt Review",
            "staging_bucket": args.staging_bucket,
            "requirements": requirements,
            "extra_packages": [
                "enterprise_agent/__init__.py",
                "enterprise_agent/agent.py",
            ],
            "service_account": args.runtime_service_account,
            "env_vars": {"VAANISETU_DOCK_URL": origin},
        },
    )
    print(runtime.api_resource.name)


if __name__ == "__main__":
    main()
