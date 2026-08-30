import secrets


def gen_ref(prefix):
    return f"{prefix}-{secrets.token_hex(4).upper()}"
