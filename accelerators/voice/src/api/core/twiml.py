"""What we tell Twilio to do with a call, in its own format, TwiML."""

from __future__ import annotations

from xml.etree import ElementTree
from xml.etree.ElementTree import Element


def twiml(*steps: Element) -> str:
    """Without any steps, Twilio hangs up."""
    response = Element("Response")
    response.extend(steps)
    return ElementTree.tostring(response, encoding="unicode")


def said(text: str, language: str) -> Element:
    """By Twilio's own voice."""
    sentence = Element("Say", language=language)
    sentence.text = text
    return sentence


def connected(url: str, **then: str) -> Element:
    """The sound goes to and from this WebSocket. Once that has closed, Twilio asks the `action` what comes next. If
    there isn't one, it goes on to the next step."""
    connect = Element("Connect", then)
    ElementTree.SubElement(connect, "Stream", url=url)
    return connect
