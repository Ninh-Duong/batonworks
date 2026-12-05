"""flow/common.py: the store work runs off the event loop."""
from __future__ import annotations

import threading
import unittest

from batonworks.flow.common import store_call


class StoreCallTest(unittest.IsolatedAsyncioTestCase):
    async def test_store_call_runs_the_operation_on_another_thread_and_returns_its_value(self) -> None:
        seen: list[int] = []

        def operation(first: int, *, second: int) -> int:
            seen.append(threading.get_ident())
            return first + second

        self.assertEqual(await store_call(operation, 1, second=2), 3)
        self.assertNotEqual(seen[0], threading.get_ident())

    async def test_an_error_of_the_operation_reaches_the_caller(self) -> None:
        def operation() -> None:
            raise KeyError("job")

        with self.assertRaises(KeyError):
            await store_call(operation)


if __name__ == "__main__":
    unittest.main()
