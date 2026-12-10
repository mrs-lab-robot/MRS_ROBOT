from server.smoke import run_smoke


def test_real_localhost_tls_websocket_to_udp_loop():
    assert run_smoke()
