import httpx
import os
from dotenv import load_dotenv

load_dotenv()

def get_api_key() -> str:
    api_key = os.getenv("OPENAI_API_KEY")
    if not api_key:
        raise ValueError("OPENAI_API_KEY environment variable is required")
    return api_key

def update_responses_url(request: httpx.Request) -> None:
    """Redirect LangChain's request to Aalto's Responses endpoint."""
    request.url = request.url.copy_with(
        path="/v1/openai/responses"
    )


api_base = "https://aalto-openai-apigw.azure-api.net"
http_client = httpx.Client()
# Used only by the Aalto Responses API
responses_http_client = httpx.Client(
    event_hooks={
        "request": [update_responses_url],
    }
)

http_client = httpx.Client()
openai_api_key = get_api_key()
neo4j_uri = os.getenv("NEO4J_URI")
neo4j_auth = (os.getenv("NEO4J_USERNAME"), os.getenv("NEO4J_PASSWORD"))
tavily_api_key = os.getenv("TAVILY_API_KEY")