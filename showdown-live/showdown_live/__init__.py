"""The Showdown bot (showdown-live/README.md): the model's side of it. The Showdown client itself is ../src (Node)."""


class Refused(Exception):
    """`start` will not run like this; the message says why. Nothing was connected."""
