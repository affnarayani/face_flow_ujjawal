import os
import sys
import json
import time
import random
from pathlib import Path
from urllib.parse import urlencode
import urllib.request
import urllib.error

from google import genai

from common.config_loader import get


def load_env(path=".env"):
    if not os.path.exists(path):
        return
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            os.environ.setdefault(key.strip(), value.strip())


load_env()

GEMINI_MODEL = "gemini-3.5-flash-lite"
MAX_PROMPT_CHARS = 1800
TARGET_PROMPT_CHARS = 1500
CHAR_BUFFER = 300
MAX_POLICY_RETRIES = 5

HEADLESS = get("headless", True)
USER_AGENT = get("user_agent", "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36")
MIN_RANDOM_WAIT = get("min_random_wait", 15)
MAX_RANDOM_WAIT = get("max_random_wait", 30)
MIN_RANDOM_WAIT_LONG = get("min_random_wait_long", 30)
MAX_RANDOM_WAIT_LONG = get("max_random_wait_long", 60)
MIN_RANDOM_WAIT_SHORT = get("min_random_wait_short", 3)
MAX_RANDOM_WAIT_SHORT = get("max_random_wait_short", 5)

IMAGE_DIR = Path("image")
IMAGE_DIR.mkdir(exist_ok=True)


def custom_random_wait(min_sec, max_sec):
    seconds = random.uniform(min_sec, max_sec)
    print(f"[WAIT] Sleeping for {seconds:.2f} seconds...", flush=True)
    time.sleep(seconds)


def count_chars(text: str) -> int:
    return len(text)


def enforce_char_limit(gemini_client, prompt: str) -> str:
    while count_chars(prompt) > MAX_PROMPT_CHARS:
        rewrite_prompt = (
            f"The following prompt exceeds {MAX_PROMPT_CHARS} characters "
            f"(current: {count_chars(prompt)}). Rewrite it to be under "
            f"{MAX_PROMPT_CHARS} characters, targeting approximately "
            f"{TARGET_PROMPT_CHARS} characters. Keep the same meaning and intent. "
            f"Return ONLY the rewritten prompt, no explanation, no markdown.\n\n"
            f"Prompt: {prompt}"
        )
        try:
            response = gemini_client.models.generate_content(
                model=GEMINI_MODEL,
                contents=[rewrite_prompt],
            )
            new_prompt = (response.text or "").strip().strip("`").strip()
            if new_prompt and count_chars(new_prompt) <= MAX_PROMPT_CHARS:
                prompt = new_prompt
                print(f"[OK] Prompt rewritten to {count_chars(prompt)} chars (under {MAX_PROMPT_CHARS} limit)", flush=True)
            else:
                print(f"[WARNING] Rewrite still {count_chars(new_prompt)} chars, retrying...", flush=True)
                prompt = new_prompt if new_prompt else prompt[:MAX_PROMPT_CHARS]
        except Exception as e:
            print(f"[ERROR] Char limit rewrite failed: {e}", flush=True)
            prompt = prompt[:MAX_PROMPT_CHARS]
    return prompt


def rewrite_for_policy(gemini_client, prompt: str, failed_prompts: list) -> str:
    failed_ref = ""
    if failed_prompts:
        failed_ref = "\n\nPreviously failed prompts (do not reuse these patterns):\n"
        for i, fp in enumerate(failed_prompts, 1):
            failed_ref += f"{i}. {fp}\n"

    rewrite_prompt = (
        f"The following image generation prompt was rejected by Bing Image Generation "
        f"for content policy violation. Rewrite it to be policy-compliant for Bing Image Generation. "
        f"Keep the core intent and subject matter but remove any policy-violating content.{failed_ref}\n\n"
        f"Original prompt: {prompt}\n\n"
        f"Return ONLY the rewritten prompt, no explanation, no markdown."
    )
    try:
        response = gemini_client.models.generate_content(
            model=GEMINI_MODEL,
            contents=[rewrite_prompt],
        )
        new_prompt = (response.text or "").strip().strip("`").strip()
        if new_prompt:
            print(f"[OK] Policy rewrite complete: {count_chars(new_prompt)} chars", flush=True)
            return new_prompt
    except Exception as e:
        print(f"[ERROR] Policy rewrite failed: {e}", flush=True)
    return prompt


def call_bing_api(prompt: str, api_key: str):
    params = {"prompt": prompt, "aspect": "square", "x_api_key": api_key}
    url = "https://bing-works.onrender.com/generate?" + urlencode(params)
    req = urllib.request.Request(url)
    try:
        with urllib.request.urlopen(req, timeout=180) as resp:
            body = resp.read().decode("utf-8")
            return resp.status, body
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", errors="replace")
        return e.code, body
    except urllib.error.URLError as e:
        return 0, f"URL error: {e}"


def download_image(url: str, dest_path: Path):
    try:
        with urllib.request.urlopen(url, timeout=60) as resp:
            data = resp.read()
        dest_path.write_bytes(data)
        return True
    except Exception as e:
        print(f"[WARNING] Failed to download {url}: {e}", flush=True)
        return False


def can_run_image_script():
    print("[STEP] Checking status in json/ujjawal_fb_topics.json...", flush=True)
    topics_file = Path("json/ujjawal_fb_topics.json")
    if not topics_file.exists():
        print("[INFO] 'json/ujjawal_fb_topics.json' not found. Execution stopped.", flush=True)
        return False, None

    try:
        with topics_file.open("r", encoding="utf-8") as f:
            topics = json.load(f)
    except Exception as e:
        print(f"[ERROR] Error reading topics file: {e}.", flush=True)
        return False, None

    if not topics or not isinstance(topics, list):
        print("[INFO] Topics list is empty.", flush=True)
        return False, None

    last_processed_item = None
    for item in topics:
        if isinstance(item, dict) and "content_generated" in item:
            last_processed_item = item

    if last_processed_item is None:
        print("[INFO] No processed entry found.", flush=True)
        return False, None

    cg = last_processed_item.get("content_generated") is True
    ig = last_processed_item.get("image_generated") is True

    if cg and not ig:
        print(f"[OK] Last post '{last_processed_item.get('topic')}' validation clear! Running Image Generation.", flush=True)
        return True, last_processed_item.get("topic")
    else:
        print(f"[INFO] Script halted! Condition did not match: content_generated={cg}, image_generated={ig}.", flush=True)
        return False, None


def update_image_status_in_json(topic_text: str):
    print("[STEP] Updating image status in json/ujjawal_fb_topics.json...", flush=True)
    topics_file = Path("json/ujjawal_fb_topics.json")
    if not topics_file.exists():
        return

    with topics_file.open("r", encoding="utf-8") as f:
        topics = json.load(f)

    for item in topics:
        if item.get("topic") == topic_text:
            item["image_generated"] = True
            break

    with topics_file.open("w", encoding="utf-8") as f:
        json.dump(topics, f, indent=4, ensure_ascii=False)
    print("[OK] Image status successfully updated (image_generated=True) in json/ujjawal_fb_topics.json", flush=True)


def run():
    print("[START] Script started", flush=True)

    can_run, topic = can_run_image_script()
    if not can_run:
        print("[INFO] Pre-conditions not met. Exiting script gracefully...", flush=True)
        sys.exit(0)

    api_key = os.getenv("API_KEY")
    if not api_key:
        print("[ERROR] API_KEY not found in environment", flush=True)
        sys.exit(1)

    gemini_api_key = os.getenv("GEMINI_API_KEY")
    if not gemini_api_key:
        print("[ERROR] GEMINI_API_KEY not found in environment", flush=True)
        sys.exit(1)

    from google import genai
    gemini_client = genai.Client(api_key=gemini_api_key)

    post_file = Path("json/post.json")
    print("[STEP] Loading post JSON...", flush=True)
    if not post_file.exists():
        print("[ERROR] 'json/post.json' file not found.", flush=True)
        sys.exit(1)

    with post_file.open("r", encoding="utf-8") as json_file:
        post_data = json.load(json_file)

    post_title = post_data.get("title", topic)
    print(f"[OK] Post Title extracted: {post_title}", flush=True)

    post_keywords = post_data.get("keywords", [])
    print(f"[OK] Post Keywords extracted: {post_keywords}", flush=True)

    base_prompt = (
        f"Create image for a Facebook post with title: '{post_title}'. Image must be in ratio 1:1. "
        f"This will be a hero image for this Facebook post. Image must be engaging. "
        f"The core idea of the image must revolve around these keywords: {', '.join(post_keywords)}."
    )

    print(f"[STEP] Initial prompt: {base_prompt} ({count_chars(base_prompt)} chars)", flush=True)

    base_prompt = enforce_char_limit(gemini_client, base_prompt)
    print(f"[STEP] Final prompt after char limit check: {base_prompt} ({count_chars(base_prompt)} chars)", flush=True)

    failed_prompts = []
    image_urls = []

    for attempt in range(1, MAX_POLICY_RETRIES + 1):
        print(f"[STEP] Calling Bing Image API (Attempt {attempt}/{MAX_POLICY_RETRIES})...", flush=True)
        status, body = call_bing_api(base_prompt, api_key)
        print(f"[API] Status: {status}", flush=True)
        print(f"[API] Body: {body[:500]}", flush=True)

        if status == 200:
            try:
                data = json.loads(body)
                if data.get("status") == "ok":
                    images = data.get("images", [])
                    image_urls = [img.get("url") for img in images if img.get("url")]
                    print(f"[OK] Got {len(image_urls)} image URLs from Bing", flush=True)
                    break
                else:
                    print(f"[WARNING] API returned non-ok status: {data}", flush=True)
            except json.JSONDecodeError as je:
                print(f"[ERROR] Failed to parse API response: {je}", flush=True)
        elif status == 400:
            try:
                error_data = json.loads(body)
                detail = error_data.get("detail", "")
                if "content policy" in detail.lower() or "policy" in detail.lower():
                    print(f"[WARNING] Policy rejected. Rewriting prompt...", flush=True)
                    failed_prompts.append(base_prompt)
                    base_prompt = rewrite_for_policy(gemini_client, base_prompt, failed_prompts)
                    base_prompt = enforce_char_limit(gemini_client, base_prompt)
                    print(f"[STEP] Retrying with rewritten prompt ({count_chars(base_prompt)} chars)", flush=True)
                    continue
            except json.JSONDecodeError:
                pass
            print(f"[ERROR] API error (status 400) that is not policy-related. Exiting.", flush=True)
            sys.exit(1)
        else:
            print(f"[ERROR] API error (status {status}): {body}", flush=True)
            sys.exit(1)

    if not image_urls:
        print("[ERROR] No images generated after all retries. Exiting.", flush=True)
        sys.exit(1)

    local_filename = IMAGE_DIR / "image.png"
    downloaded = False
    for url in image_urls:
        print(f"[STEP] Downloading image: {url}", flush=True)
        if download_image(url, local_filename):
            downloaded = True
            print(f"✅ Image downloaded successfully: {local_filename}", flush=True)
            break

    if not downloaded:
        print("[ERROR] Failed to download any image. Exiting.", flush=True)
        sys.exit(1)

    update_image_status_in_json(topic)

    custom_random_wait(MIN_RANDOM_WAIT_LONG, MAX_RANDOM_WAIT_LONG)
    print("[DONE] Image download successfully processed.", flush=True)


if __name__ == "__main__":
    run()
