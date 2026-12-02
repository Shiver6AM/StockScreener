from stockscreener import auth


def test_password_hash_roundtrip() -> None:
    h = auth.hash_password("correct horse battery staple")
    assert h != "correct horse battery staple"
    assert auth.verify_password(h, "correct horse battery staple")
    assert not auth.verify_password(h, "wrong password!!")


def test_verify_password_rejects_garbage_hash() -> None:
    assert not auth.verify_password("not-a-hash", "whatever")


def test_tokens_are_unique_and_hashed_deterministically() -> None:
    t1, t2 = auth.generate_token(), auth.generate_token()
    assert t1 != t2
    assert len(t1) >= 40
    assert auth.hash_token(t1) == auth.hash_token(t1)
    assert auth.hash_token(t1) != auth.hash_token(t2)
    assert len(auth.hash_token(t1)) == 64


def test_normalize_email() -> None:
    assert auth.normalize_email("  Me@Example.COM ") == "me@example.com"
