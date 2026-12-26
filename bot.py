
import discord
from discord.ext import commands
from openai import OpenAI
from dotenv import load_dotenv
from gtts import gTTS

import os
import sys
import shutil
import tempfile
import asyncio
import yt_dlp


# ---------------- CONFIGURATION ----------------

load_dotenv()

TOKEN = os.getenv("DISCORD_TOKEN")
GROQ_KEY = os.getenv("GROQ_API_KEY")

if os.name == "nt":
    FFMPEG_PATH = (
        r"C:\Users\Abi Vetri Velan\AppData\Local\Microsoft\WinGet\Packages"
        r"\Gyan.FFmpeg_Microsoft.Winget.Source_8wekyb3d8bbwe"
        r"\ffmpeg-9.1-full_build\bin\ffmpeg.exe"
    )
else:
    FFMPEG_PATH = shutil.which("ffmpeg") or "ffmpeg"

MODEL = "openai/gpt-oss-20b"

if not TOKEN:
    raise ValueError("DISCORD_TOKEN missing!")

if not GROQ_KEY:
    raise ValueError("GROQ_API_KEY missing!")

if os.name == "nt" and not os.path.exists(FFMPEG_PATH):
    raise FileNotFoundError("FFmpeg not found!")


# ---------------- GROQ AI ----------------

ai_client = OpenAI(
    api_key=GROQ_KEY,
    base_url="https://api.groq.com/openai/v1"
)


# ---------------- DISCORD BOT ----------------

intents = discord.Intents.default()
intents.message_content = True
intents.voice_states = True

bot = commands.Bot(
    command_prefix="!",
    intents=intents
)

connection_locks = {}
voice_locks = {}


def get_connection_lock(guild_id):
    return connection_locks.setdefault(
        guild_id,
        asyncio.Lock()
    )


def get_voice_lock(guild_id):
    return voice_locks.setdefault(
        guild_id,
        asyncio.Lock()
    )


# ---------------- VOICE CONNECTION MANAGER ----------------

async def ensure_voice(guild, channel, move=False):

    lock = get_connection_lock(guild.id)

    async with lock:

        voice = guild.voice_client

        if voice and not voice.is_connected():

            try:
                await voice.disconnect(force=True)
            except Exception:
                pass

            voice = None

        if voice is None:

            voice = await channel.connect(
                timeout=30,
                reconnect=True,
                self_deaf=False,
                self_mute=False
            )

        elif voice.channel != channel:

            if move:
                await voice.move_to(channel)
            else:
                return None

        return voice


# ---------------- MUSIC CONFIGURATION ----------------

YDL_OPTIONS = {
    "format": "bestaudio/best",
    "noplaylist": True,
    "quiet": True,
    "no_warnings": True,
    "default_search": "ytsearch",
    "source_address": "0.0.0.0"
}


# ---------------- BOT START ----------------

@bot.event
async def on_ready():

    print("--------------------------------")
    print("ABI AI VOICE BOT ONLINE!")
    print("BOT NAME:", bot.user)
    print("MUSIC PLAYER: READY")
    print("FFMPEG:", FFMPEG_PATH)
    print("--------------------------------")


# ---------------- AI TEXT REPLY ----------------

def get_ai_reply(message):

    response = ai_client.chat.completions.create(
        model=MODEL,
        messages=[
            {
                "role": "system",
                "content": (
                    "You are a friendly Discord AI assistant. "
                    "Give short, natural and helpful replies. "
                    "Reply in Tamil or English based on the user."
                )
            },
            {
                "role": "user",
                "content": message
            }
        ]
    )

    return response.choices[0].message.content.strip()


# ---------------- TEXT TO SPEECH ----------------

async def speak_reply(guild, reply, channel=None):

    lock = get_voice_lock(guild.id)

    async with lock:

        audio_file = None
        source = None

        try:

            if channel is not None:

                voice = await ensure_voice(
                    guild,
                    channel,
                    move=False
                )

            else:
                voice = guild.voice_client

            if not voice or not voice.is_connected():

                print("VOICE ERROR: Connection unavailable!")
                return

            if voice.is_playing() or voice.is_paused():

                print("VOICE BUSY: Skipping AI speech.")
                return

            print("Generating voice...")

            language = "ta" if any(
                '\u0B80' <= char <= '\u0BFF'
                for char in reply
            ) else "en"

            with tempfile.NamedTemporaryFile(
                suffix=".mp3",
                delete=False
            ) as f:

                audio_file = f.name

            tts = gTTS(
                text=reply,
                lang=language
            )

            await asyncio.to_thread(
                tts.save,
                audio_file
            )

            print("Audio generated successfully!")

            if not voice.is_connected():
                print("VOICE DISCONNECTED BEFORE PLAYBACK!")
                return

            source = discord.FFmpegOpusAudio(
                audio_file,
                executable=FFMPEG_PATH,
                options="-vn -loglevel error"
            )

            loop = asyncio.get_running_loop()
            playback_done = asyncio.Event()

            def after_playback(error):

                if error:
                    print("VOICE PLAYBACK ERROR:", repr(error))
                else:
                    print("VOICE PLAYBACK COMPLETED!")

                loop.call_soon_threadsafe(
                    playback_done.set
                )

            voice.play(
                source,
                after=after_playback
            )

            await asyncio.wait_for(
                playback_done.wait(),
                timeout=120
            )

        except asyncio.TimeoutError:

            print("VOICE ERROR: Playback timed out!")

        except Exception as e:

            print("VOICE ERROR:", repr(e))

        finally:

            if source:
                try:
                    source.cleanup()
                except Exception:
                    pass

            if audio_file and os.path.exists(audio_file):

                try:
                    os.remove(audio_file)
                except OSError:
                    print("Temporary audio cleanup failed.")


# ---------------- MUSIC SEARCH ----------------

async def search_song(song_name):

    def get_song():

        with yt_dlp.YoutubeDL(YDL_OPTIONS) as ydl:

            info = ydl.extract_info(
                f"ytsearch1:{song_name}",
                download=False
            )

            entries = info.get("entries", [])

            if not entries:
                return None

            entry = entries[0]

            return {
                "title": entry.get("title", "Unknown"),
                "url": entry.get("url"),
                "headers": entry.get("http_headers", {})
            }

    return await asyncio.to_thread(get_song)


# ---------------- PLAY SONG ----------------

@bot.command()
async def play(ctx, *, song_name):

    if not ctx.author.voice:

        await ctx.send("First join a voice channel!")
        return

    channel = ctx.author.voice.channel

    try:

        voice = await ensure_voice(
            ctx.guild,
            channel,
            move=True
        )

        await ctx.send(
            f"🔎 Searching: **{song_name}**"
        )

        song = await search_song(song_name)

        if not song or not song.get("url"):

            await ctx.send("Song not found!")
            return

        if voice.is_playing() or voice.is_paused():
            voice.stop()

        headers = song.get("headers", {})

        before_options = (
            "-reconnect 1 "
            "-reconnect_streamed 1 "
            "-reconnect_delay_max 5"
        )

        user_agent = headers.get("User-Agent", "")
        referer = headers.get("Referer", "")

        if user_agent:
            before_options += f' -user_agent "{user_agent}"'

        if referer:
            before_options += f' -referer "{referer}"'

        source = discord.FFmpegOpusAudio(
            song["url"],
            executable=FFMPEG_PATH,
            before_options=before_options,
            options="-vn -loglevel error",
            stderr=sys.stderr
        )

        def music_after(error):

            if error:
                print("MUSIC PLAYBACK ERROR:", repr(error))
            else:
                print("MUSIC PLAYBACK COMPLETED!")

        voice.play(
            source,
            after=music_after
        )

        await ctx.send(
            f"🎵 Now Playing: **{song['title']}**"
        )

    except Exception as e:

        print("MUSIC ERROR:", repr(e))

        await ctx.send(
            "Unable to play this song!"
        )


# ---------------- PAUSE SONG ----------------

@bot.command()
async def pause(ctx):

    voice = ctx.guild.voice_client

    if voice and voice.is_playing():

        voice.pause()
        await ctx.send("⏸️ Song paused!")

    else:

        await ctx.send("No song is playing!")


# ---------------- RESUME SONG ----------------

@bot.command()
async def resume(ctx):

    voice = ctx.guild.voice_client

    if voice and voice.is_paused():

        voice.resume()
        await ctx.send("▶️ Song resumed!")

    else:

        await ctx.send("No paused song!")


# ---------------- STOP SONG ----------------

@bot.command()
async def stop(ctx):

    voice = ctx.guild.voice_client

    if voice and (
        voice.is_playing() or voice.is_paused()
    ):

        voice.stop()
        await ctx.send("⏹️ Song stopped!")

    else:

        await ctx.send("No song is playing!")


# ---------------- AUTO VOICE JOIN ----------------

@bot.event
async def on_voice_state_update(member, before, after):

    if member.bot:
        return

    # Only when a user newly joins a voice channel
    if before.channel is not None:
        return

    if after.channel is None:
        return

    try:

        voice = await ensure_voice(
            member.guild,
            after.channel,
            move=False
        )

        if voice:

            print(
                "AI JOINED VOICE CHANNEL:",
                after.channel.name
            )

    except Exception as e:

        print("AUTO JOIN ERROR:", repr(e))


# ---------------- JOIN COMMAND ----------------

@bot.command()
async def join(ctx):

    if not ctx.author.voice:

        await ctx.send("First join a voice channel!")
        return

    try:

        await ensure_voice(
            ctx.guild,
            ctx.author.voice.channel,
            move=True
        )

        await ctx.send(
            "AI joined your voice channel!"
        )

    except Exception as e:

        print("JOIN ERROR:", repr(e))

        await ctx.send(
            "Voice connection failed!"
        )


# ---------------- LEAVE COMMAND ----------------

@bot.command()
async def leave(ctx):

    voice = ctx.guild.voice_client

    if voice:

        try:

            await voice.disconnect(force=True)

            await ctx.send(
                "AI left the voice channel!"
            )

        except Exception as e:

            print("LEAVE ERROR:", repr(e))
            await ctx.send("Unable to leave voice channel!")

    else:

        await ctx.send("AI is not connected!")


# ---------------- TEST VOICE ----------------

@bot.command()
async def testvoice(ctx):

    if not ctx.author.voice:

        await ctx.send("First join a voice channel!")
        return

    await ctx.send("Testing AI voice...")

    await speak_reply(
        ctx.guild,
        "Hello! This is your AI voice assistant. Voice test successful!",
        ctx.author.voice.channel
    )


# ---------------- MESSAGE EVENT ----------------

@bot.event
async def on_message(message):

    if message.author.bot:
        return

    await bot.process_commands(message)

    if message.content.startswith("!"):
        return

    if not message.guild:
        return

    if not message.content.strip():
        return

    try:

        print("USER:", message.content)

        async with message.channel.typing():

            reply = await asyncio.to_thread(
                get_ai_reply,
                message.content
            )

        print("AI REPLY:", reply)

        await message.channel.send(reply)

        # Speak only if the user is in a voice channel
        if message.author.voice:

            await speak_reply(
                message.guild,
                reply,
                message.author.voice.channel
            )

    except Exception as e:

        print("AI ERROR:", repr(e))

        await message.channel.send(
            "Sorry! AI connection error."
        )


# ---------------- RUN BOT ----------------

print("Starting ABI AI VOICE BOT...")

bot.run(TOKEN)
