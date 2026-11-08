import argparse


def greet(name):
    name = name.strip()
    if not name:
        raise ValueError('name must not be blank')
    return f'Hello, {name}!'


def main():
    parser = argparse.ArgumentParser(description='Fictional local greeting application')
    parser.add_argument('name')
    args = parser.parse_args()
    try:
        print(greet(args.name))
    except ValueError as error:
        parser.error(str(error))


if __name__ == '__main__':
    main()
