"""A signed-in buyer opens a store with the account they already have
(before this, "Sell on Straw Denim" sent signed-in users back to the home page)."""
import time

from Implementation.AuthServiceImplementation.AuthServiceImplementation import AuthServiceImplementation
from Implementation.DataSource.MemoryStore import MemoryStore
from tests.conftest import ANA, csrf_from, login

VALID = {"store_name": "Ana Studio", "tax_id": "TOAA900101AB1", "terms": "1"}


def open_page(client):
    resp = client.get("/seller/open")
    assert resp.status_code == 200, resp.status_code
    return resp.get_data(as_text=True)


def test_signed_in_buyer_gets_the_open_store_link(client):
    login(client, "ana@example.com")
    html = client.get("/").get_data(as_text=True)
    assert 'href="/seller/open"' in html
    assert "/account/access#register" not in html


def test_visitor_still_gets_the_sign_up_link(client):
    assert "/account/access#register" in client.get("/").get_data(as_text=True)


def test_buyer_opens_a_store_and_lands_on_the_dashboard(client, services):
    login(client, "ana@example.com")
    data = dict(VALID, csrf_token=csrf_from(open_page(client)))
    resp = client.post("/seller/open", data=data)
    assert resp.status_code == 302 and resp.headers["Location"].endswith("/seller")
    assert client.get("/seller").status_code == 200
    assert services.store.seller_by_user(ANA)["store_name"] == "Ana Studio"
    assert services.users.get(ANA).role == "seller"
    assert 'href="/seller/open"' not in client.get("/").get_data(as_text=True)    # now "Seller center"


def test_invalid_store_data_is_shown_and_nothing_is_created(client, services):
    login(client, "ana@example.com")
    data = {"csrf_token": csrf_from(open_page(client)), "store_name": "", "tax_id": "NOT-AN-RFC"}
    resp = client.post("/seller/open", data=data)
    html = resp.get_data(as_text=True)
    assert resp.status_code == 400
    assert "Store name is required." in html and "valid RFC" in html and "seller Terms" in html
    assert services.store.seller_by_user(ANA) is None


def test_the_form_needs_the_csrf_token(client, services):
    login(client, "ana@example.com")
    assert client.post("/seller/open", data=VALID).status_code == 400
    assert services.store.seller_by_user(ANA) is None


def test_existing_seller_goes_straight_to_the_dashboard(client):
    login(client, "carlos@urbanthread.mx")
    resp = client.get("/seller/open")
    assert resp.status_code == 302 and resp.headers["Location"].endswith("/seller")


def test_admin_cannot_open_a_store(client):
    login(client, "admin@marketplace.mx")
    assert client.get("/seller/open").status_code == 403


def test_visitor_is_asked_to_sign_in(client):
    resp = client.get("/seller/open")
    assert resp.status_code == 302 and "/account/access" in resp.headers["Location"]


def test_a_second_store_is_refused(services):
    services.auth.open_store(ANA, VALID)
    try:
        services.auth.open_store(ANA, VALID)
    except Exception as e:                       # ValidationError
        assert "already have a store" in str(e)
    else:
        raise AssertionError("a second store was created")


# ---------- several servers (Vercel): a store opened on another one ----------
class FakeOps:
    """PostgreSQL stand-in: counts how often the cache is reloaded."""
    is_memory = False

    def __init__(self):
        self.sellers, self.reads = [], 0

    def list_categories(self):
        self.reads += 1
        return []

    def list_sellers(self):
        return list(self.sellers)


def test_reload_meta_max_age():
    store = MemoryStore()
    store.ops = FakeOps()
    store.reload_meta(force=True)
    store.reload_meta(max_age=60)
    assert store.ops.reads == 1                  # fresh enough: no new read
    store._meta_loaded_at = time.monotonic() - 10
    store.reload_meta(max_age=5)
    assert store.ops.reads == 2


def test_seller_account_sees_a_store_opened_on_another_server():
    store = MemoryStore()
    store.ops = FakeOps()
    store.reload_meta(force=True)                # this server cached the sellers: none yet

    class Users:
        def get_record(self, user_id):
            return {"id_user": user_id, "name": "Ana", "email": "ana@example.com", "role": "seller"}

    auth = AuthServiceImplementation(store, Users())
    store.ops.sellers.append({"seller_id": "SEL-0013", "user_id": ANA, "store_name": "Ana Studio",
                              "status": "active"})   # written by ANOTHER server
    store._meta_loaded_at = time.monotonic() - 10
    assert auth.session_user(ANA).seller_id == "SEL-0013"


def test_buyers_never_trigger_the_extra_reload():
    store = MemoryStore()
    store.ops = FakeOps()
    store.reload_meta(force=True)

    class Users:
        def get_record(self, user_id):
            return {"id_user": user_id, "name": "Ana", "email": "ana@example.com", "role": "buyer"}

    store._meta_loaded_at = time.monotonic() - 10
    AuthServiceImplementation(store, Users()).session_user(ANA)
    assert store.ops.reads == 1
