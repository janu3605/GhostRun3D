#!/usr/bin/env node

/* ═══════════════════════════════════════════════════════════════
   GhostRun 3D — Video Capture Pipeline

   Captures the MapLibre/deck.gl race animation frame-by-frame
   using Puppeteer, piping PNG frames into FFmpeg for H.264
   encoding into a web-optimised .mp4.

   Usage:
     node capture.js [options]

   Options:
     --data <path>       Race data JSON       (default: ../frontend/data/sample-race.json)
     --url  <url>        Renderer page URL    (default: http://localhost:8000)
     --out  <path>       Output video path    (default: output/ghostrun.mp4)
     --fps  <n>          Frames per second    (default: 30)
     --width  <n>        Video width          (default: 1920)
     --height <n>        Video height         (default: 1080)
     --duration <n>      Video duration (sec) (default: 75)
     --crf <n>           H.264 quality 0-51   (default: 18)
     --preset <s>        H.264 preset         (default: slow)
     --settle <n>        Map settle delay ms  (default: 4000)
     --maptiler-key <s>  MapTiler API key     (or env MAPTILER_KEY)
     --help              Show this help

   Prerequisites:
     • FFmpeg installed and on PATH
     • FastAPI backend running (uvicorn app.main:app)
     • Valid MapTiler API key (free at https://cloud.maptiler.com)
   ═══════════════════════════════════════════════════════════════ */

const puppeteer = require('puppeteer');
const { spawn, execSync } = require('child_process');
const path = require('path');
const fs = require('fs');


// ── Configuration ──────────────────────────────────────────────────

const DEFAULTS = {
  dataPath:     path.resolve(__dirname, '../frontend/data/sample-race.json'),
  rendererUrl:  'http://localhost:8000',
  outputPath:   path.resolve(__dirname, 'output/ghostrun.mp4'),
  fps:          30,
  width:        1920,
  height:       1080,
  videoDuration: 75,
  crf:          18,
  preset:       'slow',
  settleDelay:  4000,
  maptilerKey:  process.env.MAPTILER_KEY || '',
};

function parseArgs() {
  const args = process.argv.slice(2);
  const config = { ...DEFAULTS };

  for (let i = 0; i < args.length; i++) {
    switch (args[i]) {
      case '--help': case '-h':
        // Print the header comment as help text
        const src = fs.readFileSync(__filename, 'utf-8');
        const helpBlock = src.match(/\/\*[\s\S]*?\*\//);
        if (helpBlock) console.log(helpBlock[0].replace(/\/\*|\*\//g, '').trim());
        process.exit(0);
        break;
      case '--data':         config.dataPath = path.resolve(args[++i]); break;
      case '--url':          config.rendererUrl = args[++i]; break;
      case '--out':          config.outputPath = path.resolve(args[++i]); break;
      case '--fps':          config.fps = parseInt(args[++i], 10); break;
      case '--width':        config.width = parseInt(args[++i], 10); break;
      case '--height':       config.height = parseInt(args[++i], 10); break;
      case '--duration':     config.videoDuration = parseFloat(args[++i]); break;
      case '--crf':          config.crf = parseInt(args[++i], 10); break;
      case '--preset':       config.preset = args[++i]; break;
      case '--settle':       config.settleDelay = parseInt(args[++i], 10); break;
      case '--maptiler-key': config.maptilerKey = args[++i]; break;
      default:
        console.error(`Unknown argument: ${args[i]}`);
        process.exit(1);
    }
  }

  return config;
}


// ── Pretty Logger ──────────────────────────────────────────────────

class Logger {
  constructor() {
    this.startTime = Date.now();
  }

  step(n, total, msg) {
    console.log(`\n  [${n}/${total}] ${msg}`);
  }

  info(msg) {
    console.log(`         ${msg}`);
  }

  progress(current, total) {
    const pct = Math.round((current / total) * 100);
    const barLen = 30;
    const filled = Math.round((current / total) * barLen);
    const bar = '#'.repeat(filled) + '.'.repeat(barLen - filled);

    const elapsed = (Date.now() - this.startTime) / 1000;
    const rate = current / elapsed;
    const remaining = rate > 0 ? Math.round((total - current) / rate) : 0;
    const eta = remaining > 60
      ? `${Math.floor(remaining / 60)}m ${remaining % 60}s`
      : `${remaining}s`;

    process.stdout.write(
      `\r         [${bar}] ${pct}% (${current}/${total}) ETA: ${eta}   `
    );
  }

  done(msg) {
    const elapsed = (Date.now() - this.startTime) / 1000;
    const fmt = elapsed > 60
      ? `${Math.floor(elapsed / 60)}m ${Math.round(elapsed % 60)}s`
      : `${Math.round(elapsed)}s`;
    console.log(`\n  Done! ${msg}`);
    console.log(`  Total time: ${fmt}\n`);
  }

  error(msg) {
    console.error(`\n  ERROR: ${msg}\n`);
  }
}


// ── FFmpeg Encoder ─────────────────────────────────────────────────

class FFmpegEncoder {
  constructor(config, log) {
    this.config = config;
    this.log = log;
    this.process = null;
    this.stderrChunks = [];
  }

  /**
   * Spawn an FFmpeg process that reads PNG frames from stdin
   * and writes an H.264 MP4 to the configured output path.
   */
  start() {
    const args = [
      '-y',                                // Overwrite output
      '-f', 'image2pipe',                  // Input format: piped images
      '-framerate', String(this.config.fps),
      '-vcodec', 'png',                    // Input codec: PNG
      '-i', 'pipe:0',                      // Read from stdin

      // H.264 encoding
      '-c:v', 'libx264',
      '-preset', this.config.preset,
      '-crf', String(this.config.crf),
      '-pix_fmt', 'yuv420p',              // Maximum compatibility

      // Web optimisation
      '-movflags', '+faststart',           // MOOV atom at start for streaming
      '-tune', 'animation',               // Better for synthetic content

      this.config.outputPath,
    ];

    this.log.info(`FFmpeg: ffmpeg ${args.join(' ')}`);

    this.process = spawn('ffmpeg', args, {
      stdio: ['pipe', 'pipe', 'pipe'],
    });

    // Collect stderr for diagnostics (FFmpeg logs to stderr)
    this.process.stderr.on('data', (chunk) => {
      this.stderrChunks.push(chunk.toString());
    });

    this.process.on('error', (err) => {
      if (err.code === 'ENOENT') {
        this.log.error(
          'FFmpeg not found. Install it from https://ffmpeg.org/download.html\n' +
          '         and ensure "ffmpeg" is on your system PATH.'
        );
        process.exit(1);
      }
      throw err;
    });
  }

  /** Write a single PNG frame buffer to FFmpeg's stdin. */
  writeFrame(pngBuffer) {
    return new Promise((resolve, reject) => {
      const ok = this.process.stdin.write(pngBuffer, (err) => {
        if (err) reject(err);
        else resolve();
      });
      // If backpressure, wait for drain
      if (!ok) {
        this.process.stdin.once('drain', resolve);
      }
    });
  }

  /** Close stdin and wait for FFmpeg to finish encoding. */
  async finish() {
    return new Promise((resolve, reject) => {
      this.process.on('close', (code) => {
        if (code === 0) {
          resolve();
        } else {
          const lastLines = this.stderrChunks.join('').split('\n').slice(-5).join('\n');
          reject(new Error(`FFmpeg exited with code ${code}:\n${lastLines}`));
        }
      });
      this.process.stdin.end();
    });
  }
}


// ── Capture Pipeline ───────────────────────────────────────────────

class CapturePipeline {
  constructor(config) {
    this.config = config;
    this.log = new Logger();
  }

  async run() {
    const totalSteps = 4;

    this._printHeader();
    this._validatePrereqs();

    // ── Step 1: Load race data ────────────────────────────────
    this.log.step(1, totalSteps, 'Loading race data...');
    const raceData = JSON.parse(
      fs.readFileSync(this.config.dataPath, 'utf-8')
    );
    const raceDuration = raceData.meta.race_duration_s;
    const totalFrames = Math.ceil(this.config.videoDuration * this.config.fps);
    const timeStep = raceDuration / totalFrames;

    this.log.info(`Route: ${raceData.meta.total_distance_km} km`);
    this.log.info(`Race:  ${Math.round(raceDuration)}s real -> ${this.config.videoDuration}s video`);
    this.log.info(`Frames: ${totalFrames} @ ${this.config.fps}fps`);

    // ── Step 2: Launch browser + load page ────────────────────
    this.log.step(2, totalSteps, 'Launching headless browser...');

    const browser = await puppeteer.launch({
      headless: true,
      args: [
        `--window-size=${this.config.width},${this.config.height}`,
        '--use-gl=angle',
        '--enable-webgl',
        '--ignore-gpu-blocklist',
        '--disable-web-security',
        '--no-sandbox',
        '--disable-setuid-sandbox',
        '--disable-dev-shm-usage',
      ],
      defaultViewport: {
        width: this.config.width,
        height: this.config.height,
        deviceScaleFactor: 1,
      },
    });

    const page = await browser.newPage();

    // Forward page console to Node console (for debugging)
    page.on('console', (msg) => {
      const text = msg.text();
      if (text.includes('[GhostRun]')) {
        this.log.info(`Browser: ${text}`);
      }
    });

    // Inject race data + capture mode + MapTiler key BEFORE page scripts run
    await page.evaluateOnNewDocument((data, key) => {
      window.__RACE_DATA__ = data;
      window.__CAPTURE_MODE__ = true;
      if (key) window.__MAPTILER_KEY__ = key;
    }, raceData, this.config.maptilerKey);

    // Navigate to the renderer page
    this.log.info(`Navigating to: ${this.config.rendererUrl}`);
    try {
      await page.goto(this.config.rendererUrl, {
        waitUntil: 'domcontentloaded',
        timeout: 30000,
      });
    } catch (err) {
      this.log.error(
        `Cannot reach ${this.config.rendererUrl}\n` +
        '         Is the FastAPI server running? Start it with:\n' +
        '         cd backend && uvicorn app.main:app --reload'
      );
      await browser.close();
      process.exit(1);
    }

    // Wait for the renderer to signal CAPTURE_READY
    this.log.info('Waiting for map + terrain to load...');
    try {
      await page.waitForFunction(
        'window.__ghostrun && window.__ghostrun.isReady === true',
        { timeout: 60000 }
      );
    } catch {
      this.log.error(
        'Renderer did not signal ready within 60s.\n' +
        '         Check browser console for errors. Common causes:\n' +
        '         - Invalid MapTiler API key\n' +
        '         - Network issues loading map tiles'
      );
      await browser.close();
      process.exit(1);
    }

    // Additional settle time for terrain mesh to fully resolve
    this.log.info(`Settling for ${this.config.settleDelay}ms...`);
    await new Promise(r => setTimeout(r, this.config.settleDelay));
    this.log.info('Browser ready.');

    // ── Step 3: Capture frames ────────────────────────────────
    this.log.step(3, totalSteps, 'Capturing frames...');

    const encoder = new FFmpegEncoder(this.config, this.log);
    encoder.start();

    for (let i = 0; i <= totalFrames; i++) {
      const raceTime = i * timeStep;

      // Seek the animation to the current race time
      await page.evaluate(async (t) => {
        window.__ghostrun.seekTo(t);
        await window.__ghostrun.waitForRender();
      }, raceTime);

      // Capture the frame as PNG
      const screenshot = await page.screenshot({
        type: 'png',
        encoding: 'binary',
        captureBeyondViewport: false,
      });

      // Pipe to FFmpeg
      await encoder.writeFrame(screenshot);

      // Progress update every 10 frames
      if (i % 10 === 0 || i === totalFrames) {
        this.log.progress(i, totalFrames);
      }
    }

    console.log('');  // newline after progress bar

    // ── Step 4: Finalize ──────────────────────────────────────
    this.log.step(4, totalSteps, 'Encoding final video...');

    await encoder.finish();
    await browser.close();

    // Report
    const stats = fs.statSync(this.config.outputPath);
    const sizeMB = (stats.size / (1024 * 1024)).toFixed(1);
    this.log.done(
      `Saved: ${this.config.outputPath}\n` +
      `         Size: ${sizeMB} MB | ` +
      `${this.config.width}x${this.config.height} | ` +
      `${this.config.fps}fps | ` +
      `${this.config.videoDuration}s`
    );
  }

  // ── Helpers ──────────────────────────────────────────────────

  _printHeader() {
    console.log(`
  ============================================
   GhostRun 3D - Video Capture Pipeline
  ============================================

   Resolution:  ${this.config.width}x${this.config.height} @ ${this.config.fps}fps
   Video:       ~${this.config.videoDuration}s
   Encoder:     H.264 (preset: ${this.config.preset}, CRF: ${this.config.crf})
   Output:      ${this.config.outputPath}
`);
  }

  _validatePrereqs() {
    // Check race data file exists
    if (!fs.existsSync(this.config.dataPath)) {
      this.log.error(
        `Race data not found: ${this.config.dataPath}\n` +
        '         Generate it with: cd backend && python scripts/generate_sample_data.py'
      );
      process.exit(1);
    }

    // Check FFmpeg is installed
    try {
      execSync('ffmpeg -version', { stdio: 'pipe' });
    } catch {
      this.log.error(
        'FFmpeg is not installed or not on PATH.\n' +
        '         Install from: https://ffmpeg.org/download.html'
      );
      process.exit(1);
    }

    // Check MapTiler key
    if (!this.config.maptilerKey) {
      this.log.info(
        'Warning: No MapTiler API key provided. Terrain tiles will not load.\n' +
        '         (Set MAPTILER_KEY env var or use --maptiler-key <key>)\n' +
        '         Get a free key at: https://cloud.maptiler.com/account/keys/'
      );
    }

    // Ensure output directory exists
    const outDir = path.dirname(this.config.outputPath);
    if (!fs.existsSync(outDir)) {
      fs.mkdirSync(outDir, { recursive: true });
    }
  }
}


// ── Main ───────────────────────────────────────────────────────────

async function main() {
  const config = parseArgs();
  const pipeline = new CapturePipeline(config);
  await pipeline.run();
}

main().catch((err) => {
  console.error('\n  FATAL:', err.message || err);
  process.exit(1);
});
