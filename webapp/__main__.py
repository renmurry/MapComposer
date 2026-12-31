from .server import main

if __name__ == "__main__":        # worker processes on Windows look at this file too: they must not start a second site
    main()
