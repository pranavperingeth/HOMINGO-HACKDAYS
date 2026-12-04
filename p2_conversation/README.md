# P2: Conversation AI

P2 provides the conversation handler used by P1. Its Python-module and HTTP adapters share the payload defined in `shared/CONTRACTS.md`.

## Current checkpoint

The adapters and contract tests are in place. The conversation flow is not implemented yet; the default `/turn` response is HTTP 501 until the next checkpoint.

## Connect to P1

From the repository root, install the existing P1 dependencies:

```powershell
python -m pip install -r p1_bot_core/requirements.txt
```

For in-process integration:

```powershell
$env:P2_AGENT_MODULE = "p2_conversation.api:handle_message"
```

For HTTP integration, run `python -m p2_conversation.api` (port 5002), then configure P1:

```powershell
$env:P2_AGENT_URL = "http://localhost:5002"
```

## Tests

```powershell
python -m unittest discover -s p2_conversation/tests -v
```
