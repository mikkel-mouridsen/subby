"""Tests for the Jimaku client's network handling."""

import unittest

import requests

from subby.jimaku import AuthError, JimakuClient, NetworkError


class ClientConstruction(unittest.TestCase):
    def test_requires_api_key(self):
        with self.assertRaises(AuthError):
            JimakuClient("")

    def test_split_connect_read_timeout(self):
        client = JimakuClient("key", timeout=30.0, connect_timeout=8.0)
        self.assertEqual(client.timeout, (8.0, 30.0))


class OfflineHandling(unittest.TestCase):
    def test_connection_error_becomes_network_error(self):
        client = JimakuClient("key")

        def boom(*_a, **_k):
            raise requests.ConnectionError("no route to host")

        client._session.get = boom  # type: ignore[assignment]
        with self.assertRaises(NetworkError):
            client.search("anything")

    def test_timeout_becomes_network_error(self):
        client = JimakuClient("key")

        def boom(*_a, **_k):
            raise requests.Timeout("timed out")

        client._session.get = boom  # type: ignore[assignment]
        with self.assertRaises(NetworkError):
            client.files(123)

    def test_network_error_is_jimaku_error(self):
        # window.handle_error relies on NetworkError being a JimakuError so the
        # offline hint is shown as a plain toast.
        from subby.jimaku import JimakuError

        self.assertTrue(issubclass(NetworkError, JimakuError))


if __name__ == "__main__":
    unittest.main()
