# Architecture

```text
+--------------------------+
|  DaVinci Resolve (Lua)   |   AutoNobg.lua, inside Resolve's sandbox
+------------+-------------+
             |  file mailbox: request.lua / ack.txt / response.txt
             v
+--------------------------+
|     autonobg (Blood)     |   window, CLI, MCP server, watcher
+------------+-------------+
             |  JSON-RPC 2.0 over stdio, one message per line
             v
+--------------------------+
|   Python worker (nobg)   |   torch: CUDA, MPS or CPU
+------------+-------------+
             |  raw frames through pipes, argv built by Blood
             v
+--------------------------+
|          ffmpeg          |   ProRes 4444, PNG sequence, matte
+--------------------------+
```

## Who decides what

**Blood owns every decision. Python only moves pixels.**

| Part | Language | Job |
|---|---|---|
| `core/`, `app/`, `gui/`, `mcpsrv/` | Blood | Probe media, do the frame math, build every ffmpeg command, queue jobs, draw the window, serve MCP, talk to Resolve |
| `worker/` | Python | Decode frames, run the model, encode |
| `resolve/` | Lua | Read the timeline, render when needed, import results |
| `site/` | Blood | Generate this site |

The worker never invents an ffmpeg option. It runs the argument lists it receives, so the logic that needs testing stays in one place.

## Contracts

- [Worker protocol](protocol.md): the messages between the app and the Python worker.
- [Resolve bridge](bridge.md): the mailbox and the Lua handlers.

`models.json` at the repository root lists the built-in models, and both sides read it. Models you add live in `models.user.json` in the data folder. The app passes them to the worker as `hf:owner/name`.
