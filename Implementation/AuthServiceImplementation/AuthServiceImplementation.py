"""Sign-in, registration and session user.

Security notes:
- Passwords are hashed with Argon2id (Passwords.py). Older scrypt hashes still
  work and are upgraded to Argon2id on the next successful sign-in.
- 5 failed attempts lock the email for 15 minutes (slows down brute force).
- The same generic message is used for "unknown email" and "wrong password",
  and a dummy hash is checked for unknown emails so response time does not
  reveal which emails exist.
"""
from datetime import timedelta

import logging

from Implementation.AuthServiceImplementation.Passwords import (burn_time, hash_password, needs_rehash,
                                                                verify_password)
from Interfaces.AuthServiceInterface.AuthDTO import SessionUserDTO
from Interfaces.AuthServiceInterface.AuthServiceInterface import AuthServiceInterface
from Interfaces.UserServiceInterface.UserDTO import UserForm
from Interfaces.Validators import ValidationError

MAX_ATTEMPTS = 5
LOCK_MINUTES = 15
SELLER_REFRESH_SECONDS = 5     # at most one PostgreSQL read every 5 s for a seller missing in the cache
GENERIC_ERROR = "Email or password is incorrect."
log = logging.getLogger("auth")


class AuthServiceImplementation(AuthServiceInterface):
    def __init__(self, store, users):
        self.store = store
        self.users = users          # UserServiceImplementation
        self._attempts = {}         # email -> (failures, locked_until)

    def _locked(self, email):
        failures, until = self._attempts.get(email, (0, None))
        return until is not None and until > self.store.now()

    def _fail(self, email):
        failures, _ = self._attempts.get(email, (0, None))
        failures += 1
        until = self.store.now() + timedelta(minutes=LOCK_MINUTES) if failures >= MAX_ATTEMPTS else None
        self._attempts[email] = (0 if until else failures, until)

    def sign_in(self, form):
        if self._locked(form.email):
            raise ValidationError(f"Too many failed attempts. Try again in {LOCK_MINUTES} minutes.")
        record = self.users.get_by_email(form.email)
        stored_hash = str((record or {}).get("password_hash", ""))
        if record:
            ok = verify_password(stored_hash, form.password)
        else:
            burn_time(form.password)                          # same cost as a real check
            ok = False
        if not ok:
            self._fail(form.email)
            raise ValidationError(GENERIC_ERROR)
        self._attempts.pop(form.email, None)
        if needs_rehash(stored_hash):
            self._upgrade_hash(record["id_user"], form.password)
        return self._to_session(record)

    def _upgrade_hash(self, user_id, password):
        """scrypt -> Argon2id now that the plain password is known. If saving fails
        the sign-in still works; it is retried on the next one."""
        try:
            self.users.set_password_hash(user_id, hash_password(password))
        except ValidationError:
            log.warning("Could not upgrade the password hash of %s", user_id)

    def register(self, form):
        if self.users.get_by_email(form.email):
            raise ValidationError("That email is already registered. Sign in instead.")
        user_form = UserForm(name=form.name, email=form.email, role=form.role)
        user_id = self.users.create(user_form, password_hash=hash_password(form.password),
                                    created_at=self.store.now().isoformat())
        if form.role == "seller":
            self.store.ops.create_seller({
                "user_id": user_id, "store_name": form.store_name, "tax_id": form.tax_id,
                "rating": 0.0, "status": "active", "created_at": self.store.now().isoformat()})
            self.store.reload_meta(force=True)
        return self.session_user(user_id)

    def open_store(self, user_id, form):
        """A signed-in buyer opens a store without creating a second account."""
        record = self.users.get_record(user_id)
        if record is None:
            raise ValidationError("That user no longer exists.")
        if record.get("role") == "admin":
            raise ValidationError("Administrator accounts cannot open a store.")
        self.store.reload_meta(force=True)               # never decide on a stale list
        seller = self.store.seller_by_user(user_id)
        if seller and seller["status"] == "active":
            raise ValidationError("You already have a store.")
        if seller:
            raise ValidationError("Your store is suspended. Contact an administrator.")
        self.store.ops.create_seller({
            "user_id": user_id, "store_name": form.store_name, "tax_id": form.tax_id,
            "rating": 0.0, "status": "active", "created_at": self.store.now().isoformat()})
        self.store.reload_meta(force=True)
        if record.get("role") != "seller":
            self.users.set_role(user_id, "seller")
        return self.session_user(user_id)

    def session_user(self, user_id):
        record = self.users.get_record(user_id)
        return self._to_session(record) if record else None

    def _to_session(self, record):
        seller = self.store.seller_by_user(record["id_user"])
        if seller is None and record.get("role") == "seller":
            # Hosted on several servers (Vercel): this one may not have seen a store
            # opened through another one yet. Only seller accounts pay this refresh.
            self.store.reload_meta(max_age=SELLER_REFRESH_SECONDS)
            seller = self.store.seller_by_user(record["id_user"])
        seller_id = seller["seller_id"] if seller and seller["status"] == "active" else None
        return SessionUserDTO(id_user=record["id_user"],
                              name=record.get("name") or record.get("nombre", ""),
                              email=record.get("email", ""), role=record.get("role", "buyer"),
                              seller_id=seller_id)

    @staticmethod
    def hash_password(password):
        return hash_password(password)