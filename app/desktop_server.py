import argparse

from app import create_app
from app.db import init_db


def main() -> None:
    parser = argparse.ArgumentParser(description='Servidor local do ValidaAPS Mirador Desktop.')
    parser.add_argument('--host', default='127.0.0.1')
    parser.add_argument('--port', type=int, default=5055)
    args = parser.parse_args()

    app = create_app()
    init_db(app.config['DB_PATH'])
    app.run(
        host=args.host,
        port=args.port,
        debug=False,
        use_reloader=False,
        threaded=True,
    )


if __name__ == '__main__':
    main()
