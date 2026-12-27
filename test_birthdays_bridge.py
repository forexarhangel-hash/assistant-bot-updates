from datetime import date
import html

import birthdays_bridge as bb
import calendar_bridge as cb


class Resp:
    def __init__(self, status=207, text="", headers=None):
        self.status_code = status
        self.content = text.encode("utf-8") if isinstance(text, str) else text
        self.headers = headers or {}
        self.text = self.content.decode("utf-8", errors="replace")


def multistatus(inner):
    return '<d:multistatus xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:carddav">' + inner + '</d:multistatus>'


def response(prop):
    return '<d:response><d:propstat><d:prop>' + prop + '</d:prop></d:propstat></d:response>'


PRINCIPAL = multistatus(response('<d:current-user-principal><d:href>/123/principal/</d:href></d:current-user-principal>'))
HOME = multistatus(response('<c:addressbook-home-set><d:href>/123/books/</d:href></c:addressbook-home-set>'))
BOOKS = multistatus(
    '<d:response><d:href>/123/books/</d:href><d:propstat><d:prop><d:resourcetype><d:collection/></d:resourcetype></d:prop></d:propstat></d:response>' +
    '<d:response><d:href>/123/books/default/</d:href><d:propstat><d:prop><d:displayname>Контакты</d:displayname><d:resourcetype><c:addressbook/></d:resourcetype></d:prop></d:propstat></d:response>'
)


def vcard(name, bday, phone=""):
    extra = "TEL:" + phone + "\n" if phone else ""
    return "BEGIN:VCARD\nVERSION:3.0\nFN:" + name + "\n" + ("BDAY:" + bday + "\n" if bday else "") + extra + "END:VCARD\n"


CONTACTS = multistatus(
    '<d:response><c:address-data>' + html.escape(vcard("Иван Петров", "19851228", "+7 900 000-00-00")) + '</c:address-data></d:response>' +
    '<d:response><c:address-data>' + html.escape(vcard("Мария", "--12-27")) + '</c:address-data></d:response>' +
    '<d:response><c:address-data>' + html.escape(vcard("Без даты", "")) + '</c:address-data></d:response>'
)


class FakeRequester:
    def __init__(self, contacts=CONTACTS):
        self.calls = []
        self.contacts = contacts

    def __call__(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        assert kwargs["allow_redirects"] is False
        assert kwargs["auth"] == (cb.APPLE_ID, cb.APPLE_APP_PASSWORD)
        if url == bb.CARDDAV_URL:
            return Resp(text=PRINCIPAL)
        if url.endswith('/principal/'):
            return Resp(text=HOME)
        if url.endswith('/books/'):
            return Resp(text=BOOKS)
        if url.endswith('/books/default/'):
            assert method == 'REPORT'
            return Resp(text=self.contacts)
        raise AssertionError(url)


cb.APPLE_ID = "test@example.com"
cb.APPLE_APP_PASSWORD = "secret-password"

# Форматы BDAY, группы свойств, раскрытие строк и Apple omit-year.
assert bb.parse_vcard_birthday(vcard("Иван", "19851228")) == {"name": "Иван", "month": 12, "day": 28, "year": 1985}
assert bb.parse_vcard_birthday(vcard("Мария", "--03-08"))["year"] is None
assert bb.parse_vcard_birthday(vcard("Ольга", "--0308"))["month"] == 3
assert bb.parse_vcard_birthday("BEGIN:VCARD\nitem1.FN:Анна\nitem1.BDAY:1970-02-03T00:00:00Z\nEND:VCARD")["day"] == 3
omit = bb.parse_vcard_birthday("BEGIN:VCARD\nFN:Без возраста\nBDAY:1604-05-12\nX-APPLE-OMIT-YEAR:1604\nEND:VCARD")
assert omit["year"] is None
assert bb.parse_vcard_birthday(vcard("Ошибка", "2026-99-99")) is None
assert bb.parse_vcard_birthday(vcard("Нет даты", "")) is None
assert bb.next_birthday(2, 29, date(2027, 1, 10)) == date(2027, 2, 28)
assert bb.next_birthday(2, 29, date(2027, 3, 1)) == date(2028, 2, 29)

requester = FakeRequester()
service = bb.BirthdayService(requester=requester)
status = service.status()
assert status["connected"] and status["read_only"] and status["addressbooks_count"] == 1
items = service.birthdays()
assert len(items) == 2
assert all("phone" not in item for item in items)
assert not any("TEL" in str(value) for value in service.__dict__.values())

upcoming = service.upcoming(days=0, today=date(2026, 12, 27))
assert len(upcoming) == 1 and upcoming[0]["name"] == "Мария" and upcoming[0]["days_left"] == 0
upcoming = service.upcoming(days=1, today=date(2026, 12, 27))
assert [item["name"] for item in upcoming] == ["Мария", "Иван Петров"]
ivan = next(item for item in upcoming if item["name"] == "Иван Петров")
assert ivan["turning_age"] == 41 and ivan["next_date"] == "2026-12-28"
assert {call[0] for call in requester.calls} <= {"PROPFIND", "REPORT"}

# 401 не раскрывает пароль.
class AuthRequester:
    def __call__(self, *args, **kwargs):
        return Resp(status=401, text="secret-password")

bad = bb.BirthdayService(requester=AuthRequester())
try:
    bad.status()
    raise AssertionError("401 принят")
except bb.ContactsAuthenticationError as exc:
    assert "secret-password" not in str(exc)

# Любой метод записи блокируется до сетевого обращения.
try:
    service._request("PUT", bb.CARDDAV_URL, "", 0)
    raise AssertionError("PUT разрешён")
except bb.ContactsOperationError:
    pass

print("BIRTHDAYS CARDDAV TESTS PASSED")
