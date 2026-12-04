import unittest
from unittest.mock import MagicMock

import psycopg2

from backend.app.core.database import _PooledConnection


class DatabasePoolTests(unittest.TestCase):
    def test_connection_is_rolled_back_and_returned_once(self):
        pool = MagicMock()
        connection = MagicMock()
        connection.closed = 0
        borrowed = _PooledConnection(pool, connection)

        borrowed.close()
        borrowed.close()

        connection.rollback.assert_called_once()
        pool.putconn.assert_called_once_with(connection, close=False)

    def test_broken_connection_is_discarded(self):
        pool = MagicMock()
        connection = MagicMock()
        connection.closed = 0
        connection.rollback.side_effect = psycopg2.OperationalError("broken")
        borrowed = _PooledConnection(pool, connection)

        borrowed.close()

        pool.putconn.assert_called_once_with(connection, close=True)


if __name__ == "__main__":
    unittest.main()
