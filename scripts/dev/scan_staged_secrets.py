import subprocess
import os
import re

def main():
    env_secrets = {}
    if os.path.exists(".env"):
        with open(".env", "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    k = k.strip()
                    v = v.strip().strip('"').strip("'")
                    if v and len(v) >= 6:
                        env_secrets[k] = v

    print(f"Loaded {len(env_secrets)} secrets from .env to check.")

    staged_files = subprocess.check_output(
        ["git", "diff", "--cached", "--name-only"], text=True
    ).splitlines()
    print(f"Checking {len(staged_files)} staged files...")

    findings = []

    for filepath in staged_files:
        if not os.path.exists(filepath):
            continue
        try:
            content = subprocess.check_output(
                ["git", "show", f":{filepath}"], text=True, errors="replace"
            )
        except Exception:
            continue

        for line_num, line in enumerate(content.splitlines(), 1):
            # 1. Literal env secrets
            for sec_name, sec_val in env_secrets.items():
                if sec_val in line:
                    masked_val = sec_val[:3] + "..." + sec_val[-3:] if len(sec_val) > 6 else "***"
                    findings.append(f"{filepath}:{line_num}: Secret {sec_name} ({masked_val}) found!")

            # 2. AIza (Google API keys)
            if "AIza" in line:
                findings.append(f"{filepath}:{line_num}: Potential Google API key (AIza...) found: {line.strip()[:40]}...")

            # 3. Bearer token
            bearer_matches = re.findall(r"Bearer\s+([A-Za-z0-9_\-\.]{20,})", line, re.IGNORECASE)
            for bm in bearer_matches:
                bm_lower = bm.lower()
                if "token" not in bm_lower and "example" not in bm_lower and "placeholder" not in bm_lower and "bearer" not in bm_lower:
                    masked_b = bm[:4] + "..." + bm[-4:]
                    findings.append(f"{filepath}:{line_num}: Bearer token detected: Bearer {masked_b}")

            # 4. Long suspicious token strings
            if filepath not in ["package-lock.json"]:
                long_strings = re.findall(r"([A-Za-z0-9_\-]{40,})", line)
                for ls in long_strings:
                    if any(ls == v for v in env_secrets.values()):
                        continue
                    if any(kw in line.lower() for kw in ["token", "secret", "password", "api_key", "apikey"]):
                        masked_ls = ls[:4] + "..." + ls[-4:]
                        findings.append(f"{filepath}:{line_num}: Suspicious token string near keyword: {masked_ls}")

    print("\n=== SECRET SCAN RESULTS ===")
    if not findings:
        print("PASS: ZERO secrets or sensitive tokens found in staged content!")
    else:
        print(f"FINDINGS: Found {len(findings)} potential items:")
        for f in findings:
            print(f"  - {f}")

if __name__ == "__main__":
    main()
