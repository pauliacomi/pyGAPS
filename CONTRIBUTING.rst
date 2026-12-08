============
Contributing
============

Contributions are welcome, and they are greatly appreciated! Every little bit
helps, and credit will always be given.

Bug reports
===========

When `reporting a bug <https://github.com/pauliacomi/pygaps/issues>`_ please include:

- Your operating system name and version.
- Any details about your local setup that might be helpful in
  troubleshooting.
- Detailed steps to reproduce the bug.

A helpful GitHub issue template is provided.

Documentation improvements
==========================

The package could always use more documentation, whether as part of the official
docs, in docstrings, or even on the web in blog posts, articles, and such. If
you think something is unclear, incomplete or should be rewritten, please submit
`an issue report <https://github.com/pauliacomi/pygaps/issues>`_ or make a pull
request.

Feature requests and feedback
=============================

The best way to send feedback is to file
`an an improvement proposal <https://github.com/pauliacomi/pygaps/issues>`_

If you are proposing a feature:

- Explain in detail how it would work.
- Keep the scope as narrow as possible, to make it easier to implement.
- And of course, remember that this project is developed in the
  spare time of the maintainers, and that code contributions are welcome :)

Development
===========

To set up `pyGAPS` for local development:

1. Fork `pyGAPS <https://github.com/pauliacomi/pygaps>`_
   (look for the "Fork" button).

2. Clone your fork locally, then enter the checkout::

    git clone https://github.com/YOURNAMEHERE/pyGAPS
    cd pyGAPS

3. Install `uv <https://docs.astral.sh/uv/>`_ if you haven't already::

    pip install uv

   You can also use uv to manage your Python installation::

    uv python install 3.12

4. Install the package and all development dependencies from the lock file::

    uv sync --frozen --all-groups

   To build the documentation, install the Pandoc executable and ensure it is
   on your ``PATH``. Build the HTML docs locally with::

    uv run --frozen --no-sync sphinx-build -E -j auto -b html docs docs/_build/html

   The documentation test suite can be run with::

    uv run --frozen --no-default-groups --group docs --group test pytest tests/documentation -m documentation -v

   The ``spelling`` dependency group includes the documentation dependencies
   and ``sphinxcontrib-spelling``. Spelling checks also require the system
   Enchant library and an installed ``en_GB`` dictionary. After installing
   those, run Sphinx with ``SPELLCHECK`` enabled, for example::

    SPELLCHECK=1 uv run --frozen --no-default-groups --group spelling sphinx-build -E -b spelling docs docs/_build/spelling

   In PowerShell, set the environment variable first with
   ``$env:SPELLCHECK = "1"`` and then run the Sphinx command without the
   ``SPELLCHECK=1`` prefix.

5. Create a branch for local development. This project uses the
   `GIT FLOW <https://www.gitkraken.com/learn/git/git-flow>`_ model::

    git checkout -b name-of-your-bugfix-or-feature

   Now you can make your changes locally.

6. When you're done making changes, run the default test suite::

    uv run --frozen pytest

   Tests marked ``network`` are excluded from the default suite. To run those
   tests, which contact external services, use::

    uv run --frozen pytest -m network

   The AIF writer's schema tests use the upstream AIF v1.0.0 dictionary
   rather than a local copy. To run just those checks::

    uv run --frozen pytest tests/parsing/test_aif.py -m network

7. Commit your changes and push your branch to GitHub::

    git add .
    git commit -m "Your detailed description of your changes."
    git push origin name-of-your-bugfix-or-feature

8. Submit a pull request through the GitHub website. Testing on all environments
   will be automatically performed.

Pull Request Guidelines
-----------------------

If you need some code review or feedback while you're developing the code just
make the pull request.

For merging, you should:

1. Include passing tests (run ``uv run --frozen pytest``) [1]_.
2. Update documentation when there's new API, functionality etc.
3. Add a note to ``CHANGELOG.rst`` about the changes.
4. Add yourself to ``AUTHORS.rst``.

.. [1] If you don't have all the necessary python versions available
       locally you can rely on GitHub - it will
       `run the tests <https://github.com/pauliacomi/pyGAPS/actions>`_
       for each change you add in the pull request.
