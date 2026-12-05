# Testing standard

A starter standard. Replace it with your own rules: the Test agent reads it through `kb__search` and `kb__read`.

- **Test behavior, not implementation.** A test states what the acceptance criterion promises, using public names only: functions, endpoints, commands and their documented results.
- **One criterion per test.** Name the test after the behavior, for example `rejects_an_order_with_no_lines`.
- **Cover success and failure.** Every criterion gets a passing case, and every documented error gets a failing case. Add the edge values the ticket names (empty, maximum, duplicate).
- **Fail first.** A new test must fail before the change and pass after it.
- **Offline and repeatable.** Mock the network, clocks, random values and external services. A test needs no real account, no real data and no particular machine.
- **Bounded.** Every wait has a timeout. A test never sleeps to "give something time".
- **Tests are locked.** Once the Test agent has written them, the Writer cannot edit them. A test that is wrong is reported to the user, not changed by the Writer.
