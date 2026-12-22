# @openms-insight/contracts

The view protocol of [OpenMS-Insight](https://github.com/t0mdavid-m/OpenMS-Insight):
the messages between a view and the engine that feeds it, as TypeScript types
and runtime validators. No UI, no transport, no runtime dependencies.

The same protocol has a Python binding (`openms_insight.contracts`), and both
bindings are checked against the shared JSON fixtures shipped in `fixtures/`.
The protocol itself is described in
[docs/view-protocol.md](https://github.com/t0mdavid-m/OpenMS-Insight/blob/main/docs/view-protocol.md).

```sh
npm install @openms-insight/contracts
```

```ts
import { validateToView, ProtocolError, type ToEngine } from '@openms-insight/contracts'

socket.onmessage = (event) => {
  try {
    const message = validateToView(JSON.parse(event.data)) // render | selection | error
    // ...
  } catch (err) {
    if (err instanceof ProtocolError) console.warn(err.message)
  }
}

const select: ToEngine = { /* select, request, window, annotate or event */ }
```

- `validateToView(message)`: engine to view (`render`, `selection`, `error`).
- `validateToEngine(message)`: view to engine (`select`, `request`, `window`,
  `annotate`, `event`).
- Both return the typed message or throw `ProtocolError`.
- `@openms-insight/contracts/fixtures/...`: valid and invalid example messages
  for each direction, to test another binding against.

## License

BSD-3-Clause
