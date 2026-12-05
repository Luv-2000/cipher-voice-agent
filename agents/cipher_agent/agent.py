"""Entrypoint loaded by `adk web agents`."""

from cipher.agent import build_cipher_agent

root_agent = build_cipher_agent()
