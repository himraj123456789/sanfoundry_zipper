import base64
import hashlib
import hmac
import json
import os
import secrets
import statistics
import time
from typing import Dict, Tuple

import pandas as pd
import streamlit as st
from cryptography.hazmat.primitives import hashes, padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM, ChaCha20Poly1305
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

# -------------------------------------------------------------------
# Symmetric Crypto Lab
# No "Crypto" / PyCryptodome dependency is required.
# Algorithms:
#   AES-256-GCM
#   ChaCha20-Poly1305
#   AES-256-CBC + HMAC-SHA256 (Encrypt-then-MAC)
#   AES-256-CTR + HMAC-SHA256 (Encrypt-then-MAC)
# -------------------------------------------------------------------

st.set_page_config(
    page_title="Symmetric Crypto Lab",
    page_icon="🔐",
    layout="wide",
)

FORMAT_NAME = "SCLAB"
FORMAT_VERSION = 1
DEFAULT_ITERATIONS = 300_000
SALT_LEN = 16
NONCE_LEN = 12
MAC_LEN = 32


def derive_keys(password: str, phrase: str, salt: bytes, iterations: int) -> Tuple[bytes, bytes]:
    """Derive separate 256-bit encryption and MAC keys from password + phrase."""
    if not password:
        raise ValueError("Enter a password.")
    # Length-prefixing avoids ambiguous concatenations.
    p = password.encode("utf-8")
    q = phrase.encode("utf-8")
    material = len(p).to_bytes(4, "big") + p + len(q).to_bytes(4, "big") + q
    kdf = PBKDF2HMAC(
        algorithm=hashes.SHA256(),
        length=64,
        salt=salt,
        iterations=iterations,
    )
    derived = kdf.derive(material)
    return derived[:32], derived[32:]


def build_envelope(algorithm: str, salt: bytes, nonce: bytes, ciphertext: bytes,
                   tag: bytes, iterations: int, filename: str = "") -> bytes:
    data = {
        "format": FORMAT_NAME,
        "version": FORMAT_VERSION,
        "algorithm": algorithm,
        "kdf": "PBKDF2-HMAC-SHA256",
        "iterations": iterations,
        "salt": base64.b64encode(salt).decode("ascii"),
        "nonce": base64.b64encode(nonce).decode("ascii"),
        "ciphertext": base64.b64encode(ciphertext).decode("ascii"),
        "tag": base64.b64encode(tag).decode("ascii"),
        "filename": filename,
    }
    return json.dumps(data, separators=(",", ":")).encode("utf-8")


def parse_envelope(blob: bytes) -> Dict:
    try:
        obj = json.loads(blob.decode("utf-8"))
        if obj.get("format") != FORMAT_NAME or obj.get("version") != FORMAT_VERSION:
            raise ValueError("This is not a supported Symmetric Crypto Lab file.")
        for field in ("algorithm", "iterations", "salt", "nonce", "ciphertext", "tag"):
            if field not in obj:
                raise ValueError(f"Encrypted data is missing field: {field}")
        return obj
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("Invalid encrypted file. It must be a .sclab file created by this app.") from exc


def encrypt_bytes(plaintext: bytes, password: str, phrase: str, algorithm: str,
                  iterations: int, filename: str = "") -> bytes:
    salt = os.urandom(SALT_LEN)
    enc_key, mac_key = derive_keys(password, phrase, salt, iterations)

    if algorithm == "AES-256-GCM":
        nonce = os.urandom(NONCE_LEN)
        combined = AESGCM(enc_key).encrypt(nonce, plaintext, None)
        ciphertext, tag = combined[:-16], combined[-16:]

    elif algorithm == "ChaCha20-Poly1305":
        nonce = os.urandom(NONCE_LEN)
        combined = ChaCha20Poly1305(enc_key).encrypt(nonce, plaintext, None)
        ciphertext, tag = combined[:-16], combined[-16:]

    elif algorithm == "AES-256-CBC + HMAC-SHA256":
        iv = os.urandom(16)
        padder = padding.PKCS7(algorithms.AES.block_size).padder()
        padded = padder.update(plaintext) + padder.finalize()
        cipher = Cipher(algorithms.AES(enc_key), modes.CBC(iv))
        encryptor = cipher.encryptor()
        ciphertext = encryptor.update(padded) + encryptor.finalize()
        nonce = iv
        tag = hmac.new(mac_key, algorithm.encode() + nonce + ciphertext, hashlib.sha256).digest()

    elif algorithm == "AES-256-CTR + HMAC-SHA256":
        nonce = os.urandom(16)
        cipher = Cipher(algorithms.AES(enc_key), modes.CTR(nonce))
        encryptor = cipher.encryptor()
        ciphertext = encryptor.update(plaintext) + encryptor.finalize()
        tag = hmac.new(mac_key, algorithm.encode() + nonce + ciphertext, hashlib.sha256).digest()

    else:
        raise ValueError("Unsupported algorithm.")

    return build_envelope(algorithm, salt, nonce, ciphertext, tag, iterations, filename)


def decrypt_bytes(envelope: bytes, password: str, phrase: str) -> Tuple[bytes, str]:
    obj = parse_envelope(envelope)
    algorithm = obj["algorithm"]
    iterations = int(obj["iterations"])
    salt = base64.b64decode(obj["salt"])
    nonce = base64.b64decode(obj["nonce"])
    ciphertext = base64.b64decode(obj["ciphertext"])
    tag = base64.b64decode(obj["tag"])
    enc_key, mac_key = derive_keys(password, phrase, salt, iterations)

    try:
        if algorithm == "AES-256-GCM":
            plaintext = AESGCM(enc_key).decrypt(nonce, ciphertext + tag, None)

        elif algorithm == "ChaCha20-Poly1305":
            plaintext = ChaCha20Poly1305(enc_key).decrypt(nonce, ciphertext + tag, None)

        elif algorithm == "AES-256-CBC + HMAC-SHA256":
            expected = hmac.new(
                mac_key, algorithm.encode() + nonce + ciphertext, hashlib.sha256
            ).digest()
            if not hmac.compare_digest(tag, expected):
                raise ValueError("Authentication failed: wrong password or modified data.")
            cipher = Cipher(algorithms.AES(enc_key), modes.CBC(nonce))
            decryptor = cipher.decryptor()
            padded = decryptor.update(ciphertext) + decryptor.finalize()
            unpadder = padding.PKCS7(algorithms.AES.block_size).unpadder()
            plaintext = unpadder.update(padded) + unpadder.finalize()

        elif algorithm == "AES-256-CTR + HMAC-SHA256":
            expected = hmac.new(
                mac_key, algorithm.encode() + nonce + ciphertext, hashlib.sha256
            ).digest()
            if not hmac.compare_digest(tag, expected):
                raise ValueError("Authentication failed: wrong password or modified data.")
            cipher = Cipher(algorithms.AES(enc_key), modes.CTR(nonce))
            decryptor = cipher.decryptor()
            plaintext = decryptor.update(ciphertext) + decryptor.finalize()

        else:
            raise ValueError(f"Unsupported algorithm in file: {algorithm}")

    except Exception as exc:
        if isinstance(exc, ValueError) and str(exc).startswith("Authentication failed"):
            raise
        raise ValueError("Decryption failed. Check the password/phrase or file integrity.") from exc

    return plaintext, obj.get("filename", "")


def password_inputs(prefix: str):
    c1, c2 = st.columns(2)
    with c1:
        password = st.text_input("Password", type="password", key=f"{prefix}_password")
    with c2:
        phrase = st.text_input(
            "Extra secret phrase (optional)", type="password", key=f"{prefix}_phrase",
            help="This is combined with your password. Keep both secret."
        )
    return password, phrase


def format_seconds(value: float) -> str:
    if value < 0.001:
        return f"{value * 1_000_000:.1f} µs"
    if value < 1:
        return f"{value * 1000:.2f} ms"
    return f"{value:.3f} s"


st.title("🔐 Symmetric Cryptography Lab")
st.caption("Learn text encryption, file encryption, and compare authenticated symmetric algorithms.")

with st.expander("How this app protects your data", expanded=False):
    st.markdown(
        """
        - A password and optional extra phrase are processed with **PBKDF2-HMAC-SHA256**.
        - A fresh random **salt** is generated for every encryption. The salt is stored with the encrypted data; it is not a secret.
        - AES-GCM and ChaCha20-Poly1305 provide encryption plus integrity/authentication.
        - CBC and CTR are paired with HMAC-SHA256 using separate derived keys.
        - DES and 3DES are intentionally not included: they are obsolete, and removing them avoids the separate `Crypto` dependency.
        """
    )

algorithms_list = [
    "AES-256-GCM",
    "ChaCha20-Poly1305",
    "AES-256-CBC + HMAC-SHA256",
    "AES-256-CTR + HMAC-SHA256",
]

tab_text, tab_file, tab_bench = st.tabs(
    ["📝 Text encryption", "📁 File encryption", "📊 Algorithm benchmark"]
)

# ----------------------------- TEXT TAB -----------------------------
with tab_text:
    st.subheader("Encrypt and decrypt text")
    st.write("Enter a message, choose an algorithm, and protect it with a password.")
    text_algorithm = st.selectbox("Encryption algorithm", algorithms_list, key="text_algorithm")
    text_password, text_phrase = password_inputs("text")
    iterations = st.select_slider(
        "PBKDF2 iterations",
        options=[100_000, 200_000, 300_000, 500_000, 600_000],
        value=DEFAULT_ITERATIONS,
        key="text_iterations",
    )

    message = st.text_area("Plaintext", height=140, placeholder="Type your secret message...")
    if st.button("🔒 Encrypt text", type="primary", key="encrypt_text"):
        try:
            if not message:
                st.warning("Enter some text first.")
            elif not text_password:
                st.warning("Enter a password.")
            else:
                encrypted = encrypt_bytes(
                    message.encode("utf-8"), text_password, text_phrase,
                    text_algorithm, iterations
                )
                encoded = base64.b64encode(encrypted).decode("ascii")
                st.session_state["text_ciphertext"] = encoded
                # Update the actual Streamlit widget state so the result appears immediately.
                st.session_state["text_ciphertext_editor"] = encoded
                st.success("Text encrypted successfully.")
        except Exception as exc:
            st.error(str(exc))

    ciphertext_input = st.text_area(
        "Encrypted text (Base64 .sclab envelope)",
        value=st.session_state.get("text_ciphertext", ""),
        height=150,
        key="text_ciphertext_editor",
        help="You can decrypt the generated output or paste a previously saved encrypted string."
    )
    if st.button("🔓 Decrypt text", key="decrypt_text"):
        try:
            if not text_password:
                st.warning("Enter the same password used for encryption.")
            elif not ciphertext_input.strip():
                st.warning("Paste encrypted text first.")
            else:
                raw = base64.b64decode(ciphertext_input.strip(), validate=True)
                plaintext, _ = decrypt_bytes(raw, text_password, text_phrase)
                st.success("Decryption successful.")
                st.text_area("Recovered plaintext", plaintext.decode("utf-8"), height=140)
        except Exception as exc:
            st.error(str(exc))

# ----------------------------- FILE TAB -----------------------------
with tab_file:
    st.subheader("Encrypt and decrypt files")
    st.info("Encrypted files are saved in the .sclab format. Keep your password and phrase safe.")
    file_algorithm = st.selectbox("File encryption algorithm", algorithms_list, key="file_algorithm")
    file_password, file_phrase = password_inputs("file")
    file_iterations = st.select_slider(
        "PBKDF2 iterations for files",
        options=[100_000, 200_000, 300_000, 500_000, 600_000],
        value=DEFAULT_ITERATIONS,
        key="file_iterations",
    )

    uploaded = st.file_uploader("Choose a file to encrypt", key="file_to_encrypt")
    if st.button("🔒 Encrypt uploaded file", type="primary", key="encrypt_file"):
        try:
            if uploaded is None:
                st.warning("Upload a file first.")
            elif not file_password:
                st.warning("Enter a password.")
            else:
                file_data = uploaded.getvalue()
                encrypted_file = encrypt_bytes(
                    file_data, file_password, file_phrase, file_algorithm,
                    file_iterations, filename=uploaded.name
                )
                safe_name = uploaded.name.replace("/", "_").replace("\\", "_")
                st.success("File encrypted successfully.")
                st.download_button(
                    "⬇️ Download encrypted file",
                    data=encrypted_file,
                    file_name=safe_name + ".sclab",
                    mime="application/octet-stream",
                    key="download_encrypted_file",
                )
        except Exception as exc:
            st.error(str(exc))

    st.divider()
    st.markdown("#### Decrypt an existing .sclab file")
    encrypted_upload = st.file_uploader(
        "Choose an encrypted .sclab file", type=["sclab", "json"], key="file_to_decrypt"
    )
    if st.button("🔓 Decrypt uploaded file", key="decrypt_file"):
        try:
            if encrypted_upload is None:
                st.warning("Upload an encrypted file first.")
            elif not file_password:
                st.warning("Enter the original password and phrase.")
            else:
                recovered, original_name = decrypt_bytes(
                    encrypted_upload.getvalue(), file_password, file_phrase
                )
                output_name = original_name or "decrypted_file"
                st.session_state["decrypted_file_bytes"] = recovered
                st.session_state["decrypted_file_name"] = output_name
                st.success("File decrypted successfully.")
        except Exception as exc:
            st.error(str(exc))

    if "decrypted_file_bytes" in st.session_state:
        st.download_button(
            "⬇️ Download decrypted file",
            data=st.session_state["decrypted_file_bytes"],
            file_name=st.session_state.get("decrypted_file_name", "decrypted_file"),
            key="download_decrypted_file",
        )

# ----------------------------- BENCHMARK TAB -----------------------------
with tab_bench:
    st.subheader("Compare encryption algorithms")
    st.write("This benchmark measures the complete password-based workflow, including PBKDF2 key derivation.")
    bench_password = st.text_input("Benchmark password", value="DemoPassword-2026", type="password")
    bench_phrase = st.text_input("Benchmark extra phrase (optional)", type="password")
    bench_iterations = st.selectbox(
        "PBKDF2 iterations",
        [100_000, 200_000, 300_000],
        index=0,
        key="bench_iterations",
    )
    repeats = st.slider("Number of repetitions", 1, 5, 2)
    sample_choice = st.radio("Benchmark input", ["Sample text", "Generated data"], horizontal=True)
    if sample_choice == "Sample text":
        sample = (
            "Symmetric cryptography protects information using a shared secret key. "
            "AES-GCM and ChaCha20-Poly1305 also authenticate the encrypted data. "
        ).encode("utf-8") * 20
        st.caption(f"Sample size: {len(sample):,} bytes")
    else:
        size_mb = st.slider("Generated data size (MB)", 1, 10, 2)
        sample = secrets.token_bytes(size_mb * 1024 * 1024)
        st.caption(f"Generated size: {len(sample):,} bytes")

    if st.button("▶️ Run benchmark", type="primary", key="run_benchmark"):
        if not bench_password:
            st.warning("Enter a benchmark password.")
        else:
            rows = []
            progress = st.progress(0)
            total = len(algorithms_list) * repeats
            completed = 0
            for algorithm in algorithms_list:
                enc_times, dec_times = [], []
                correct = True
                try:
                    for _ in range(repeats):
                        start = time.perf_counter()
                        blob = encrypt_bytes(
                            sample, bench_password, bench_phrase, algorithm,
                            int(bench_iterations)
                        )
                        enc_times.append(time.perf_counter() - start)

                        start = time.perf_counter()
                        recovered, _ = decrypt_bytes(blob, bench_password, bench_phrase)
                        dec_times.append(time.perf_counter() - start)
                        correct = correct and (recovered == sample)
                        completed += 1
                        progress.progress(completed / total)

                    avg_enc = statistics.mean(enc_times)
                    avg_dec = statistics.mean(dec_times)
                    rows.append({
                        "Algorithm": algorithm,
                        "Avg encryption": avg_enc,
                        "Avg decryption": avg_dec,
                        "Encryption throughput (MB/s)": (len(sample) / (1024 * 1024)) / avg_enc if avg_enc else 0,
                        "Decryption throughput (MB/s)": (len(sample) / (1024 * 1024)) / avg_dec if avg_dec else 0,
                        "Output size (bytes)": len(blob),
                        "Correct": "Yes" if correct else "No",
                    })
                except Exception as exc:
                    rows.append({
                        "Algorithm": algorithm,
                        "Avg encryption": None,
                        "Avg decryption": None,
                        "Encryption throughput (MB/s)": None,
                        "Decryption throughput (MB/s)": None,
                        "Output size (bytes)": None,
                        "Correct": f"Error: {exc}",
                    })

            df = pd.DataFrame(rows)
            st.session_state["benchmark_df"] = df
            st.success("Benchmark completed.")

    if "benchmark_df" in st.session_state:
        df = st.session_state["benchmark_df"]
        display_df = df.copy()
        for col in ["Avg encryption", "Avg decryption"]:
            display_df[col] = display_df[col].apply(
                lambda x: format_seconds(x) if pd.notna(x) and isinstance(x, (int, float)) else x
            )
        for col in ["Encryption throughput (MB/s)", "Decryption throughput (MB/s)"]:
            display_df[col] = display_df[col].apply(
                lambda x: round(x, 3) if pd.notna(x) and isinstance(x, (int, float)) else x
            )
        st.dataframe(display_df, use_container_width=True, hide_index=True)

        chart_df = df.dropna(subset=["Avg encryption", "Avg decryption"]).set_index("Algorithm")
        if not chart_df.empty:
            st.markdown("#### Average time (lower is faster)")
            st.bar_chart(chart_df[["Avg encryption", "Avg decryption"]])
        st.download_button(
            "⬇️ Download benchmark CSV",
            data=df.to_csv(index=False).encode("utf-8"),
            file_name="symmetric_crypto_benchmark.csv",
            mime="text/csv",
        )

st.divider()
st.caption(
    "Educational demonstration only. Use established, audited tools and secure key management for production. "
    "Never reuse a nonce with the same key in AES-GCM or ChaCha20-Poly1305."
)
