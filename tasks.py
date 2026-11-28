from invoke import task


@task
def check(context):
    """Check lint, formatting, and isolated tests."""
    context.run("ruff check .")
    context.run("ruff format --check .")
    context.run("pytest -m 'not integration'")
