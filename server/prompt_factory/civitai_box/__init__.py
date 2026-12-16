"""The CivitAI box: CivitAI's computers as one more render box of the Forge.

    book.py    which of MY model files CivitAI has, and what CivitAI calls them
    graph.py   turns a workflow the Forge made into one CivitAI accepts
    api.py     talks to CivitAI (send a job, look at it, get the pictures)
    server.py  speaks ComfyUI to the Forge and CivitAI to CivitAI

It runs as its own small program, so a fix here never needs a Forge restart.
"""
