import argparse
import sys
from .inputs import InputError, read_inputs
from .judge import judge
from .patterns import find_claims
from .report import claim_line, escape_controls, exit_code, summary


class SafeArgumentParser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        super().error(escape_controls(message))


def main() -> int:
    parser = SafeArgumentParser(prog='report-check', description='Check report claims against evidence.')
    for option in ('report', 'changed-files', 'check-log', 'exit-code'):
        parser.add_argument('--' + option, required=True)
    args = parser.parse_args()
    try:
        text, evidence = read_inputs(args.report, args.changed_files, args.check_log, args.exit_code)
    except InputError as error:
        print(escape_controls(str(error)), file=sys.stderr)
        return 2
    results = [judge(claim, evidence) for claim in find_claims(text)]
    for result in results:
        print(claim_line(result))
    print(summary(results))
    return exit_code(results)


if __name__ == '__main__':
    sys.exit(main())
