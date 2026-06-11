import re
import os
import asyncio
import random
import discord
print(discord.__version__)
import time
import json
from pathlib import Path
from typing import Optional, List
from discord.ext import commands, tasks

user_token = os.environ['token']
spam_id = os.environ['spam_id']
version = 'v2.3'
prefix = "."

P2Assistant = 854233015475109888
poketwo = 716390085896962058
Pokename = 874910942490677270
authorized_ids = [Pokename, poketwo, P2Assistant]
client = commands.Bot(command_prefix=prefix)
intervals = [3.6, 2.8, 3.0, 3.2, 3.4]
workflow_locks = set() 

TIMEZONE_CONFIG_FILE = "timezone_config.json"
timezone_config = {}

def load_timezone_config():
    global timezone_config
    if os.path.exists(TIMEZONE_CONFIG_FILE):
        with open(TIMEZONE_CONFIG_FILE, 'r') as f:
            timezone_config = json.load(f)
    else:
        timezone_config = {}

def save_timezone_config():
    with open(TIMEZONE_CONFIG_FILE, 'w') as f:
        json.dump(timezone_config, f, indent=4)

# --- Pokemon list loading ---

POKEMON_LISTS = {}

def load_pokemon_lists():
    list_files = {
        'event': 'event.txt',
        'eevee': 'eevee.txt',
        'eevos': 'eevos.txt',
        'rare': 'rare.txt',
        'regional': 'regional.txt',
        'gmax': 'gmax.txt',
        'paradox': 'paradox.txt',
        'collection': 'collection.txt'
    }
    base_path = Path(__file__).parent
    for list_name, filename in list_files.items():
        filepath = base_path / filename
        if filepath.exists():
            with open(filepath, 'r', encoding='utf-8') as f:
                pokemon = [line.strip().lower() for line in f if line.strip()]
                POKEMON_LISTS[list_name] = set(pokemon)
        else:
            POKEMON_LISTS[list_name] = set()

load_pokemon_lists()

# --- Ping detection helpers ---

POKEMON_PATTERNS = [
    r"^##\s*<:[^:]*:\d+>\s*([a-zA-Z\s.''-]+?)(?:〖[^〖]*〗)?\s*$",
    r"^##\s*([a-zA-Z\s.''-]+?)\s*<:[^:]*:\d+>(?:〖[^〖]*〗)?\s*$",
    r"^##\s*([a-zA-Z\s.''-]+?)(?:〖[^〖]*〗)?\s*<:[^:]*:\d+>\s*$",
    r"^##\s*([a-zA-Z\s.''-]+?)(?:〖[^〖]*〗)?(?:\s|$)",
    r"##\s*(?:<:[^:]*:\d+>\s*)?([a-zA-Z\s.''-]+?)(?:\s*<:[^:]*:\d+>)?(?:〖[^〖]*〗|【[^】]*】)?\s*$",
    r"^([a-zA-Z\s.''-]+?)[:]?,?\s*[\d.]+%",
    r"<<([^>]+)>>",
    r"\*\*([^*]+)\*\*",
    r"^([a-zA-Z\s.''-]+)\s*$"
]

def extract_text_from_message(message: discord.Message) -> str:
    return message.content.lower()

def extract_pokemon(content: str) -> Optional[str]:
    for pattern in POKEMON_PATTERNS:
        match = re.search(pattern, content, re.IGNORECASE | re.MULTILINE)
        if match and match.group(1).strip():
            pokemon = match.group(1).strip()
            pokemon = re.sub(r'\s*(?:\*\*|level\s+\d+|lv\.?\s*\d+|:\s*[\d.]+%).*$', '', pokemon, flags=re.IGNORECASE)
            pokemon = re.sub(r'(?:〖[^〖]*〗|【[^】]*】)', '', pokemon)
            pokemon = re.sub(r':[a-zA-Z0-9_+-]+:', '', pokemon)
            pokemon = re.sub(r'<:[^:]+:\d+>', '', pokemon)
            pokemon = re.sub(r'^\s*##?\s*', '', pokemon)
            pokemon = re.sub(r'\s+', ' ', pokemon).strip()

            if (2 <= len(pokemon) <= 50 and
                re.match(r"^[a-zA-Z\s.''-]+$", pokemon) and
                not re.match(r'^\d+$', pokemon)):

                replacements = {
                    r"\bFarfetch'd\b": "Farfetch'd",
                    r"\bSir['\s]*Fetch'd\b": "Sirfetch'd",
                    r"\bMr\.\s*Mime\b": "Mr. Mime",
                    r"\bMime\s*Jr\.?\b": "Mime Jr.",
                }
                for pat, replacement in replacements.items():
                    pokemon = re.sub(pat, replacement, pokemon, flags=re.IGNORECASE)

                return pokemon
    return None

def has_active_users(content: str, message: discord.Message) -> bool:
    if message.role_mentions:
        return True
    active_users = 0
    monitored_bot_ids = {P2Assistant, poketwo, Pokename}
    for user in message.mentions:
        if user.id in monitored_bot_ids:
            continue
        if re.search(rf'\b{user.id}\s*\(AFK\)', content, re.IGNORECASE):
            continue
        active_users += 1
    content_no_emojis = re.sub(r'<:[^:]*:\d+>', '', content)
    for match in re.finditer(r'\b(\d{15,20})\s*(?:\(AFK\))?', content_no_emojis, re.IGNORECASE):
        user_id_str = match.group(0)
        user_id = int(match.group(1))
        if user_id in monitored_bot_ids:
            continue
        if '(AFK)' in user_id_str.upper():
            continue
        active_users += 1
    return active_users > 0

def is_ping_message(message: discord.Message) -> bool:
    content = extract_text_from_message(message)
    if message.author.id == P2Assistant:
        has_mentions = bool(message.mentions or message.role_mentions or re.search(r'<@[!&]?\d+>', content))
        has_pokemon = extract_pokemon(content) is not None
        has_active = has_active_users(content, message)
        return bool(has_mentions and has_pokemon and has_active)
    elif message.author.id == Pokename:
        has_user_pings = bool(message.mentions or re.search(r'<@!?\d+>|\b\d{15,20}\b', content))
        has_active = has_active_users(content, message)
        return bool(has_user_pings and has_active)
    return False

def get_pokemon_category(pokemon_name: str) -> str:
    pokemon_lower = pokemon_name.lower().strip()
    if "eevee" in pokemon_lower:
        return 'eevee'
    for list_name, pokemon_set in POKEMON_LISTS.items():
        if pokemon_lower in pokemon_set:
            return list_name
    return 'collection'

# --- Channel workflow ---

async def find_or_create_category(guild: discord.Guild, base_keyword: str) -> Optional[discord.CategoryChannel]:
    for category in guild.categories:
        if base_keyword.lower() in category.name.lower():
            channel_count = len([c for c in guild.channels if c.category_id == category.id])
            if channel_count < 50:
                return category
    max_num = 0
    for cat in guild.categories:
        if base_keyword.lower() in cat.name.lower():
            match = re.search(r'\d+', cat.name)
            if match:
                max_num = max(max_num, int(match.group()))
    next_num = max_num + 1
    try:
        return await guild.create_category(f'{base_keyword} {next_num}')
    except Exception as e:
        print(f'Failed to create category: {e}')
        return None

async def move_channel(channel: discord.TextChannel, pokemon_name: str, category_keyword: str):
    if channel.id in workflow_locks:
        return
    workflow_locks.add(channel.id)

    try:
        sanitized_name = re.sub(r'[^a-z0-9\s-]', '', pokemon_name.lower())
        sanitized_name = re.sub(r'\s+', '-', sanitized_name).strip('-')[:100] or 'pokemon'

        try:
            await channel.clone(name=channel.name)
        except Exception as e:
            print(f'Clone failed: {e}')
            return

        try:
            await channel.edit(name=sanitized_name)
        except Exception as e:
            print(f'Rename failed: {e}')
            return

        try:
            await asyncio.sleep(1)
            await channel.send('<@716390085896962058> redirect 1 2 3 4 5 6 7 8 9 10', delete_after=2)
        except Exception:
            pass

        target_category = await find_or_create_category(channel.guild, category_keyword)
        if not target_category:
            print(f'No category found for {category_keyword}')
            return

        try:
            await channel.edit(category=target_category, sync_permissions=True)
        except discord.HTTPException as e:
            if 'maximum number of channels' in str(e).lower():
                max_num = 0
                for cat in channel.guild.categories:
                    if category_keyword.lower() in cat.name.lower():
                        m = re.search(r'\d+', cat.name)
                        if m:
                            max_num = max(max_num, int(m.group()))
                try:
                    new_cat = await channel.guild.create_category(f'{category_keyword} {max_num + 1}')
                    await channel.edit(category=new_cat, sync_permissions=True)
                except Exception as overflow_e:
                    print(f'Overflow category failed: {overflow_e}')
            else:
                print(f'Move failed: {e}')

    finally:
        workflow_locks.discard(channel.id)

# --- Spam task ---

@tasks.loop(seconds=random.choice(intervals))
async def spam():
    channel = client.get_channel(int(spam_id))
    if channel is None: return
    message_content = ''.join(random.sample(['1', '2', '3', '4', '5', '6', '7', '8', '9', '0'], 7) * 5)
    try:
        await channel.send(message_content)
    except:
        await asyncio.sleep(60)

@spam.before_loop
async def before_spam():
    await client.wait_until_ready()

# --- Timezone ping loop ---

@tasks.loop(hours=12)
async def timezone_ping_loop():
    for guild_id, guild_data in timezone_config.items():
        if not guild_data.get("enabled", False):
            continue
        channel_id = guild_data.get("channel_id")
        location1 = guild_data.get("location1")
        location2 = guild_data.get("location2")
        last_location = guild_data.get("last_location", "location2")
        if not all([channel_id, location1, location2]):
            continue
        channel = client.get_channel(int(channel_id))
        if not channel:
            continue
        next_location = location1 if last_location == "location2" else location2
        try:
            await channel.send(f"<@716390085896962058> tz {next_location}")
            timezone_config[guild_id]["last_location"] = "location1" if next_location == location1 else "location2"
            save_timezone_config()
        except Exception as e:
            print(f"Error sending timezone ping: {e}")

@timezone_ping_loop.before_loop
async def before_timezone_ping_loop():
    await client.wait_until_ready()

# --- Events ---

@client.event
async def on_ready():
    print(f'Logged in as {client.user.name} ✅')
    load_timezone_config()
    timezone_ping_loop.start()
    spam.start()

CATEGORY_KEYWORD_MAP = {
    'event': 'Event',
    'rare': 'Rare',
    'regional': 'Regional',
    'gmax': 'Gmax',
    'paradox': 'Paradox',
    'collection': 'Collection',
    'eevee': 'Eevee',
    'eevos': 'Eevos',
}

@client.event
async def on_message(message):
    channel = client.get_channel(message.channel.id)
    in_spawn = channel and channel.category and 'spawn' in channel.category.name.lower()

    # P2 Assistant or Pokename logic
    if message.author.id in (P2Assistant, Pokename):
        if is_ping_message(message):
            text = extract_text_from_message(message)
            pokemon = extract_pokemon(text)
            if pokemon:
                category_key = get_pokemon_category(pokemon)
                category_keyword = CATEGORY_KEYWORD_MAP.get(category_key, 'Collection')
                asyncio.create_task(move_channel(channel, pokemon, category_keyword))
        return

    # Manual hint trigger
    content_stripped = message.content.strip()
    is_hint_trigger = (
        content_stripped.lower() == 'h' or
        re.match(r'^<@!?\d+>\s*h$', content_stripped, re.IGNORECASE)
    )
    if is_hint_trigger and message.author.id not in (P2Assistant, Pokename, poketwo):
        try:
            await asyncio.sleep(3)
            found_pokemon = None
            async for hint_msg in message.channel.history(limit=15):
                if hint_msg.created_at.timestamp() <= message.created_at.timestamp():
                    continue
                if hint_msg.author.id not in (P2Assistant, Pokename):
                    continue
                hint_text = hint_msg.content
                match = re.search(r'possible\s+(?:pok[eé]mon|pokemon):\s*([^,\n\r]+)', hint_text, re.IGNORECASE)
                if match:
                    found_pokemon = match.group(1).strip()
                    found_pokemon = re.sub(r'\s*\([^)]*\).*$', '', found_pokemon).strip()
                if not found_pokemon:
                    match = re.search(r'\*{0,2}1\)\s*([^(*\n]+?)\s*\(\d+(?:\.\d+)?%\)\*{0,2}', hint_text)
                    if match:
                        found_pokemon = match.group(1).strip()
                if not found_pokemon and hint_msg.embeds:
                    for embed in hint_msg.embeds:
                        embed_text = (embed.description or '') + '\n' + '\n'.join([f.value for f in embed.fields])
                        match = re.search(r'\*{0,2}1\)\s*([^(*\n]+?)\s*\(\d+(?:\.\d+)?%\)\*{0,2}', embed_text)
                        if match:
                            found_pokemon = match.group(1).strip()
                            break
                if found_pokemon: break

            if found_pokemon:
                category_key = get_pokemon_category(found_pokemon)
                category_keyword = CATEGORY_KEYWORD_MAP.get(category_key, 'Collection')
                asyncio.create_task(move_channel(channel, found_pokemon, category_keyword))
        except Exception as e:
            print(f'Manual hint trigger error: {e}')
        return

    await client.process_commands(message)

# --- Commands ---

@client.command(aliases=['Say'])
@commands.has_permissions(administrator=True)
async def say(ctx, *, args):
    await ctx.send(args)
    await ctx.message.delete()

@client.command()
@commands.has_permissions(administrator=True)
async def start(ctx):
    spam.start()
    await ctx.send('Started Spammer!')

@client.command()
@commands.has_permissions(administrator=True)
async def stop(ctx):
    spam.cancel()
    await ctx.send('Stopped Spammer!')

@client.command()
async def cmd(ctx):
    await ctx.send("Available commands: .say, .start, .stop, .tz_setup, .tz_status")

client.run(user_token)
