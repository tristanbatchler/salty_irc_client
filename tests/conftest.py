from hypothesis import settings

# Run with `uv run pytest --hypothesis-profile=thorough` for a longer search.
settings.register_profile("thorough", max_examples=20_000, deadline=None)
