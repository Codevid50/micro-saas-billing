import os
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from fastapi import HTTPException
from jose import jwt
from pydantic import ValidationError

from auth import (
    ALGORITHM,
    AuthConfigurationError,
    PasswordHashError,
    create_access_token,
    get_current_user,
    hash_password,
    verify_password,
)
from schemas import UserCreate


TEST_SECRET = "test-only-signing-key-with-at-least-32-characters"


class PasswordAuthenticationTests(unittest.TestCase):
    def test_hash_and_verify_use_the_same_first_72_utf8_bytes(self):
        long_password = "a" * 72 + "different suffix"
        password_hash = hash_password(long_password)

        self.assertTrue(verify_password("a" * 72 + "another suffix", password_hash))
        self.assertFalse(verify_password("b" * 72, password_hash))

    def test_empty_and_malformed_credentials_fail_cleanly(self):
        valid_hash = hash_password("valid-password")

        self.assertFalse(verify_password("", valid_hash))
        self.assertFalse(verify_password("valid-password", "not-a-bcrypt-hash"))
        self.assertFalse(verify_password("valid-password", None))

    def test_unexpected_verification_failure_is_a_failed_login(self):
        with self.assertLogs("auth", level="ERROR"):
            with patch("auth.bcrypt.checkpw", side_effect=RuntimeError("backend failure")):
                self.assertFalse(
                    verify_password("valid-password", hash_password("valid-password"))
                )

    def test_hash_rejects_empty_or_non_utf8_text_without_crypto_exception(self):
        for password in ("", "bad\ud800value"):
            with self.subTest(password=repr(password)):
                with self.assertRaises(PasswordHashError):
                    hash_password(password)

    def test_signup_validation_rejects_empty_null_and_non_utf8_passwords(self):
        valid = {"email": "person@example.com"}
        for password in ("", None, "bad\ud800value"):
            with self.subTest(password=repr(password)):
                with self.assertRaises(ValidationError):
                    UserCreate(**valid, password=password)

    def test_signup_validation_accepts_passwords_longer_than_bcrypt_limit(self):
        user = UserCreate(email="person@example.com", password="p" * 100)
        self.assertEqual(len(user.password), 100)


class TokenValidationTests(unittest.TestCase):
    def setUp(self):
        self.secret_patch = patch.dict(os.environ, {"SECRET_KEY": TEST_SECRET})
        self.secret_patch.start()
        self.addCleanup(self.secret_patch.stop)

    def test_expired_token_has_specific_unauthorized_response(self):
        token = jwt.encode(
            {
                "sub": "person@example.com",
                "exp": datetime.now(timezone.utc) - timedelta(minutes=1),
            },
            TEST_SECRET,
            algorithm=ALGORITHM,
        )

        with self.assertRaises(HTTPException) as raised:
            get_current_user(token=token, db=None)

        self.assertEqual(raised.exception.status_code, 401)
        self.assertEqual(raised.exception.detail, "Access token has expired")
        self.assertEqual(raised.exception.headers, {"WWW-Authenticate": "Bearer"})

    def test_tampered_and_malformed_tokens_have_generic_unauthorized_response(self):
        valid_token = create_access_token({"sub": "person@example.com"})
        tokens = [valid_token[:-1] + ("a" if valid_token[-1] != "a" else "b"), "not.a.jwt"]

        for token in tokens:
            with self.subTest(token=token):
                with self.assertRaises(HTTPException) as raised:
                    get_current_user(token=token, db=None)

                self.assertEqual(raised.exception.status_code, 401)
                self.assertEqual(raised.exception.detail, "Invalid access token")
                self.assertEqual(raised.exception.headers, {"WWW-Authenticate": "Bearer"})

    def test_missing_or_short_signing_key_does_not_use_a_default(self):
        for secret in (None, "too-short"):
            with self.subTest(secret=secret), patch.dict(
                os.environ, {"SECRET_KEY": secret} if secret else {}, clear=secret is None
            ):
                if secret is None:
                    os.environ.pop("SECRET_KEY", None)
                with self.assertRaises(AuthConfigurationError):
                    create_access_token({"sub": "person@example.com"})


if __name__ == "__main__":
    unittest.main()
