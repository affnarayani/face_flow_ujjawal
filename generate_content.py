import os
import sys
import json
import time
import random
from pathlib import Path

from dotenv import load_dotenv
from google import genai

from common.config_loader import get

load_dotenv()

GEMINI_MODEL = "gemini-3.5-flash-lite"

HEADLESS = get("headless", True)
USER_AGENT = get("user_agent", "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36")
MIN_RANDOM_WAIT = get("min_random_wait", 15)
MAX_RANDOM_WAIT = get("max_random_wait", 30)
MIN_RANDOM_WAIT_LONG = get("min_random_wait_long", 30)
MAX_RANDOM_WAIT_LONG = get("max_random_wait_long", 60)


def custom_random_wait(min_sec, max_sec):
    seconds = random.uniform(min_sec, max_sec)
    print(f"[WAIT] Sleeping for {seconds:.2f} seconds...", flush=True)
    time.sleep(seconds)


def can_run_script() -> bool:
    print("[STEP] Checking last post status in json/ujjawal_fb_topics.json...", flush=True)
    topics_file = Path("json/ujjawal_fb_topics.json")
    if not topics_file.exists():
        print("[WARNING] 'json/ujjawal_fb_topics.json' not found. Proceeding by default...", flush=True)
        return True

    try:
        with topics_file.open("r", encoding="utf-8") as f:
            topics = json.load(f)
    except Exception as e:
        print(f"[WARNING] Error reading topics file: {e}. Proceeding...", flush=True)
        return True

    if not topics or not isinstance(topics, list):
        print("[OK] Topics list is empty. Proceeding...", flush=True)
        return True

    last_processed_item = None
    for item in topics:
        if isinstance(item, dict) and "content_generated" in item:
            last_processed_item = item

    if last_processed_item is None:
        print("[OK] First post detected (No previous history found). Proceeding...", flush=True)
        return True

    cg = last_processed_item.get("content_generated") is True
    ig = last_processed_item.get("image_generated") is True
    p = last_processed_item.get("posted") is True

    if cg and ig and p:
        print(f"[OK] Last post '{last_processed_item.get('topic')}' has all three keys True. Script continuing.", flush=True)
        return True
    else:
        print(f"[INFO] Script halted! Last post '{last_processed_item.get('topic')}' is not complete: content_generated={cg}, image_generated={ig}, posted={p}.", flush=True)
        return False


def get_next_topic_from_json() -> str:
    print("[STEP] Reading json/ujjawal_fb_topics.json...", flush=True)
    topics_file = Path("json/ujjawal_fb_topics.json")
    if not topics_file.exists():
        raise FileNotFoundError("❌ 'json/ujjawal_fb_topics.json' file not found.")

    with topics_file.open("r", encoding="utf-8") as f:
        topics = json.load(f)

    if not topics:
        raise ValueError("❌ 'json/ujjawal_fb_topics.json' is empty.")

    for item in topics:
        if "content_generated" not in item:
            selected_topic = item["topic"]
            print(f"[OK] Selected next topic: '{selected_topic}'", flush=True)
            return selected_topic

    raise ValueError("❌ No new unprocessed topic found in 'json/ujjawal_fb_topics.json'.")


def update_topic_status_in_json(topic_text: str):
    print("[STEP] Updating topic status in json/ujjawal_fb_topics.json...", flush=True)
    topics_file = Path("json/ujjawal_fb_topics.json")
    if not topics_file.exists():
        return

    with topics_file.open("r", encoding="utf-8") as f:
        topics = json.load(f)

    for item in topics:
        if item.get("topic") == topic_text:
            item["content_generated"] = True
            item["image_generated"] = False
            item["posted"] = False
            break

    with topics_file.open("w", encoding="utf-8") as f:
        json.dump(topics, f, indent=4, ensure_ascii=False)
    print("[OK] Topic status successfully updated (content_generated=True) in json/ujjawal_fb_topics.json", flush=True)


def generate_facebook_post(gemini_client, topic: str) -> dict:
    prompt = (
        f"IMPORTANT: Your entire response must be valid JSON only. "
        f"STRICTLY: Do not output any text, explanation, markdown, commentary, or notes before or after the JSON.\n\n"
        f"You are an elite Facebook ghostwriter who specializes in creating high-performing educational posts that generate engagement, saves, shares, and comments.\n\n"
        f"Write a Facebook post on the topic: '{topic}'.\n\n"
        f"PRIMARY OBJECTIVE:\n"
        f"Create a post that teaches one valuable concept while keeping readers engaged until the end.\n"
        f"The post should feel naturally written by a knowledgeable professional, not by an AI, textbook, lawyer, journalist, or academic writer.\n\n"
        f"TARGET AUDIENCE:\n"
        f"Professionals, founders, students, working adults, and general readers with little or no prior knowledge of the topic.\n\n"
        f"FACEBOOK WRITING RULES:\n"
        f"- Target length: 150-220 words.\n"
        f"- Use short paragraphs.\n"
        f"- Optimize for mobile reading.\n"
        f"- Use natural line breaks frequently.\n"
        f"- Write in a conversational yet authoritative tone.\n"
        f"- Avoid jargon whenever possible.\n"
        f"- If technical terms are necessary, explain them simply.\n"
        f"- Avoid sounding like an article, textbook, legal document, or lecture.\n"
        f"- Avoid generic filler.\n"
        f"- Avoid repeating the same point.\n"
        f"- Avoid phrases such as:\n"
        f"  'It is important to understand'\n"
        f"  'Understanding this helps'\n"
        f"  'In conclusion'\n"
        f"  'Let's discuss'\n"
        f"  'Here's why'\n\n"
        f"CONTENT REQUIREMENTS:\n"
        f"- Start with a strong curiosity-driven hook.\n"
        f"- The first 2 lines must make readers want to continue.\n"
        f"- Introduce a common misconception, surprising fact, or misunderstood aspect of the topic.\n"
        f"- Explain the concept in a simple and practical way.\n"
        f"- Include at least one insight that makes readers think:\n"
        f"  'I didn't know that.'\n"
        f"- Focus on clarity over completeness.\n"
        f"- Readers should learn one useful thing in under 30 seconds.\n\n"
        f"POST STRUCTURE:\n"
        f"1. Hook\n"
        f"2. Misconception or surprising insight\n"
        f"3. Clear explanation\n"
        f"4. Practical takeaway\n"
        f"5. Comment-driving question directly related to the topic\n\n"
        f"OUTPUT FORMAT:\n"
        f"Return ONLY this JSON structure:\n\n"
        f"{{\n"
        f'  "title": "{topic}",\n'
        f'  "p1": "Hook and curiosity-driven opening...",\n'
        f'  "p2": "Misconception or surprising insight...",\n'
        f'  "p3": "Explanation and practical takeaway...",\n'
        f'  "conclusion": "Topic-related question designed to encourage comments...",\n'
        f'  "keywords": ["hashtag1", "hashtag2", "hashtag3", "hashtag4", "hashtag5"]\n'
        f"}}\n\n"
        f"STRICT RULES:\n"
        f"- 'title' must exactly match '{topic}'.\n"
        f"- 'keywords' must contain exactly 5 relevant hashtags without the '#' symbol.\n"
        f"- Do not use markdown headings.\n"
        f"- Do not use numbered lists.\n"
        f"- Do not use bullet points.\n"
        f"- Do not include emojis unless they genuinely improve readability.\n"
        f"- Ensure the conclusion question is directly related to the main insight of the post.\n"
        f"- Return valid JSON only."
    )

    print("[STEP] Sending prompt to Gemini for content generation...", flush=True)
    response = gemini_client.models.generate_content(
        model=GEMINI_MODEL,
        contents=[prompt],
    )

    text = (response.text or "").strip()
    text = text.strip("`").strip()
    if text.startswith("json"):
        text = text[len("json"):].strip()
    if text.startswith("```"):
        text = text.split("```", 1)[-1]
    if text.endswith("```"):
        text = text.rsplit("```", 1)[0]
    text = text.strip()

    print(f"[STEP] Gemini response length: {len(text)} chars", flush=True)

    try:
        parsed_json = json.loads(text)
    except json.JSONDecodeError as je:
        print(f"[ERROR] Failed to parse Gemini JSON response: {je}", flush=True)
        print(f"[DEBUG] Raw response: {text[:500]}", flush=True)
        raise

    parsed_json["title"] = topic
    return parsed_json


def run():
    print("[START] Script started", flush=True)

    if not can_run_script():
        print("[INFO] Conditions not met. Exiting script gracefully...", flush=True)
        sys.exit(0)

    post_file = Path("json/post.json")
    with post_file.open("w", encoding="utf-8") as f:
        f.write("")
    print("[OK] 'json/post.json' cleared/initialized at the start of the run.", flush=True)

    try:
        topic = get_next_topic_from_json()
    except Exception as e:
        print(f"[ERROR] Error reading config files: {e}", flush=True)
        sys.exit(1)

    gemini_api_key = os.getenv("GEMINI_API_KEY")
    if not gemini_api_key:
        print("[ERROR] GEMINI_API_KEY not found in environment", flush=True)
        sys.exit(1)

    gemini_client = genai.Client(api_key=gemini_api_key)

    try:
        parsed_json = generate_facebook_post(gemini_client, topic)

        print("[STEP] Saving to json/post.json...", flush=True)
        with post_file.open("w", encoding="utf-8") as f:
            json.dump(parsed_json, f, indent=4, ensure_ascii=False)
        print("[OK] Facebook post successfully saved to json/post.json", flush=True)

        update_topic_status_in_json(topic)

    except Exception as e:
        print(f"[ERROR] Content generation failed: {e}", flush=True)
        sys.exit(1)

    print("[STEP] Performing random wait before normal exit...", flush=True)
    custom_random_wait(MIN_RANDOM_WAIT, MAX_RANDOM_WAIT)

    print("[DONE] Script finished", flush=True)


if __name__ == "__main__":
    run()
