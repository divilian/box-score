def pytest_addoption(parser):
    parser.addoption("--no-mongo", action="store_true",
                     help="Skip tests that start a temporary mongod.")
