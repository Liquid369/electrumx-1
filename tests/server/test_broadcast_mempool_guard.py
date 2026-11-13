'''Daemon.broadcast_transaction must not hand pivxd a tx already in its mempool.

TryATMP (rpc/rawtransaction.cpp:816) leaves its promise unset in that case and blocks the
RPC thread forever, and -rpcthreads defaults to 4.

Sync wrappers, so this runs under plain python with no async pytest plugin installed.
'''

import asyncio
import json
import os

from electrumx.lib import coins
from electrumx.lib import tx as tx_lib
from electrumx.lib.hash import hash_to_hex_str
from electrumx.server.daemon import Daemon, DaemonError

NO_SUCH_TX = {'code': -5, 'message': 'No such mempool or blockchain transaction'}


def run(coro):
    '''Own loop, never touching the ambient one. tests/server/test_pivx_sapling_reorg.py
    drives its coroutines through asyncio.get_event_loop(); closing and clearing that loop
    here fails all 122 of those tests when they run after this file.'''
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


class StubDaemon(Daemon):
    '''Exercises the real broadcast_transaction. Daemon.__init__ is skipped on purpose:
    the method under test touches only getrawtransaction and _send_single.'''

    def __init__(self, in_mempool):
        self.in_mempool = in_mempool
        self.probed = []
        self.sent = []

    async def getrawtransaction(self, hex_hash, verbose=False):
        self.probed.append(hex_hash)
        if self.in_mempool:
            return 'ab' * 32
        raise DaemonError(NO_SUCH_TX)

    async def _send_single(self, method, params=None):
        self.sent.append((method, params))
        return 'daemon-return-value'


def real_shield_tx():
    '''A real mainnet shield tx: raw bytes plus the txid pivxd reported for it.'''
    path = os.path.join(os.path.dirname(os.path.dirname(__file__)),
                        'blocks', 'pivx_mainnet_5057529.json')
    with open(path) as f:
        block = json.load(f)
    raw = bytes.fromhex(block['block'])
    deser = tx_lib.DeserializerPIVX(
        raw, start=coins.Pivx.static_header_len(block['height']))
    deser._read_varint()  # tx count, as read_tx_block does
    for expected_txid in block['tx']:
        start = deser.cursor
        tx = deser.read_tx()
        if isinstance(tx, tx_lib.TxPIVXSapling):
            return raw[start:deser.cursor], expected_txid
    raise AssertionError('fixture has no shield tx')


def test_already_in_mempool_is_not_rebroadcast():
    raw_tx, txid = real_shield_tx()
    d = StubDaemon(in_mempool=True)

    result = run(d.broadcast_transaction(raw_tx.hex()))

    # probed under the txid pivxd itself reported, or the guard silently never fires
    assert d.probed == [txid]
    assert d.sent == []
    assert result == txid


def test_unknown_tx_is_broadcast():
    raw_tx, txid = real_shield_tx()
    d = StubDaemon(in_mempool=False)

    result = run(d.broadcast_transaction(raw_tx.hex()))

    assert d.probed == [txid]
    assert d.sent == [('sendrawtransaction', (raw_tx.hex(),))]
    assert result == 'daemon-return-value'


def test_guard_txid_matches_deserializer():
    raw_tx, txid = real_shield_tx()
    assert hash_to_hex_str(tx_lib.DeserializerPIVX.TX_HASH_FN(raw_tx)) == txid


if __name__ == '__main__':
    test_already_in_mempool_is_not_rebroadcast()
    test_unknown_tx_is_broadcast()
    test_guard_txid_matches_deserializer()
    print('ok')
