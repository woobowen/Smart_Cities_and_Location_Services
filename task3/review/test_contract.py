"""Public CLI contract rejection against disposable snapshots."""
from hashlib import sha256
from pathlib import Path
import json
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

import check


def run(root, *args):
    result = subprocess.run([sys.executable, '-B', root/'review/check.py', *args],
                            capture_output=True, text=True)
    return result.returncode, result.stdout, result.stderr


def replace(path, content):
    # Only fixture bytes are writable. A read-only source remains untouched.
    if path.exists():
        path.chmod(0o600)
    path.write_bytes(content)


def main():
    cases = {}
    with TemporaryDirectory() as tmp:
        root = Path(tmp)/'task3'
        shutil.copytree(check.BASE, root)
        contract = root/'review/contract.md'
        manifest = root/'review/r154_manifest.json'
        original = contract.read_bytes()
        original_manifest = manifest.read_bytes()
        old = root/'evidence/full/freeze.json'
        old_bytes = old.read_bytes()
        code, out, _ = run(root)
        assert code == 0 and json.loads(out)['receipt'] == 'R1.5.4-CPU'
        worker = root/'cpu/worker.py'
        worker_bytes = worker.read_bytes()
        replace(worker, worker_bytes+b'\n')
        rc, _, err = run(root)
        assert rc != 0 and 'ValueError: cpu/worker.py' in err
        cases['changed_cpu_worker'] = {'exit_code': rc, 'reason': 'cpu/worker.py'}
        replace(worker, worker_bytes)
        extra = root/'cpu/unregistered.py'
        extra.write_bytes(b'# fixture')
        rc, _, err = run(root)
        assert rc != 0 and 'ValueError: candidate executable coverage' in err
        cases['extra_cpu_module'] = {'exit_code': rc, 'reason': 'candidate executable coverage'}
        extra.unlink()
        mutations = {'append': original+b'\nfixture\n',
                     'equal_length': bytes([original[0] ^ 1])+original[1:],
                     'line_endings': original.replace(b'\n', b'\r\n')}
        for name, contents in mutations.items():
            assert contents != original
            replace(contract, contents)
            code, _, err = run(root)
            assert code != 0 and 'ValueError: review/contract.md' in err, name
            cases[name] = {'exit_code': code, 'reason': 'review/contract.md'}
        contract.unlink()
        code, _, err = run(root)
        assert code != 0 and 'ValueError: review/contract.md' in err
        cases['missing'] = {'exit_code': code, 'reason': 'review/contract.md'}
        shadow = root/'review/fixture-contract'
        shadow.write_bytes(original)
        contract.symlink_to(shadow.name)
        code, _, err = run(root)
        assert code != 0 and 'ValueError: review/contract.md' in err
        cases['same_bytes_symlink'] = {'exit_code': code, 'reason': 'review/contract.md'}
        contract.unlink()
        shadow.unlink()
        changed = json.loads(original_manifest)
        changed['candidate']['review/contract.md'] = sha256(mutations['append']).hexdigest()
        replace(contract, mutations['append'])
        replace(manifest, check.canonical(changed))
        code, _, err = run(root)
        assert code != 0 and 'ValueError: review/contract.md' in err
        cases['simultaneous_candidate_repin'] = {'exit_code': code, 'reason': 'review/contract.md'}
        replace(contract, original)
        replace(manifest, original_manifest)
        replace(old, old_bytes+b'\n')
        code, _, err = run(root)
        assert code != 0 and 'ValueError: evidence/full/freeze.json' in err
        cases['frozen_evidence'] = {'exit_code': code, 'reason': 'evidence/full/freeze.json'}
        replace(old, old_bytes)
        elsewhere = Path(tmp)/'manifest-copy.json'
        elsewhere.write_bytes(original_manifest)
        manifest.unlink()
        manifest.symlink_to(elsewhere)
        code, _, err = run(root)
        assert code != 0 and 'ValueError: current manifest path' in err
        cases['manifest_symlink'] = {'exit_code': code, 'reason': 'current manifest path'}
        manifest.unlink()
        replace(manifest, original_manifest)
        alias = Path(tmp)/'alias'
        alias.symlink_to(root, target_is_directory=True)
        code, _, err = run(alias)
        assert code != 0 and 'ValueError: public verifier path' in err
        cases['entry_parent_symlink'] = {'exit_code': code, 'reason': 'public verifier path'}
        code, out, _ = run(root)
        receipt = json.loads(out)
        assert code == 0 and receipt['choice'] == 'WEEK7' and receipt['registry'] == 1224
        cases['restored'] = {'exit_code': code, 'receipt': receipt}
        assert check.sha(check.BASE/'review/contract.md') == check.R1_CONTRACT_SHA
    print(json.dumps(cases, indent=2))


if __name__ == '__main__':
    main()
