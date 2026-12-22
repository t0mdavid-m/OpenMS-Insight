"""Hosts: how views and the engine reach each other in a given framework.

``rendering/bridge.py`` is the Streamlit host (it moves here later, ADR 0002);
``hosts.server`` serves views on a plain web page over WebSockets;
``hosts.desktop`` runs that server for the Tauri desktop shell (``desktop/``).
"""
