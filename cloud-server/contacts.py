"""
A simple name -> email address book, so you can say "email my mentor"
instead of reciting an email address out loud. Edit contacts.json yourself
to add people — there's no voice command for adding a contact, since
getting an email address exactly right by voice is error-prone.
"""
import os
import json

CONTACTS_FILE = os.path.join(os.path.dirname(__file__), "contacts.json")


def _load() -> dict:
    if not os.path.exists(CONTACTS_FILE):
        return {}
    with open(CONTACTS_FILE) as f:
        return json.load(f)


def resolve(name: str) -> str | None:
    contacts = _load()
    name = name.lower().strip()
    for known_name, email in contacts.items():
        if known_name.lower() in name or name in known_name.lower():
            return email
    return None
