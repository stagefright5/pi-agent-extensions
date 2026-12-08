import { spawn } from 'node:child_process';
import { StringDecoder } from 'node:string_decoder';

const MAX_LINE_LENGTH = 4096;
const STARTED_PATTERN = /^Started (?:.*\s)?#([1-9][0-9]*)$/;
const COMPLETED_PATTERN = /^Completed (?:.*\s)?#([1-9][0-9]*)\s*:\s*[A-Z_]+$/;

export function formatBuildUrl(jobUrl, buildNumber) {
    const number = String(buildNumber ?? '').trim();
    if (!/^[1-9][0-9]*$/.test(number)) return null;
    const base = String(jobUrl ?? '')
        .trim()
        .replace(/\/+$/, '');
    if (!base) return null;
    return `${base}/${number}/`;
}

export function parseBuildLine(line) {
    const clean = String(line ?? '')
        .replace(/\r$/, '')
        .trimEnd();
    const started = STARTED_PATTERN.exec(clean);
    if (started) return { event: 'started', buildNumber: started[1] };
    const completed = COMPLETED_PATTERN.exec(clean);
    if (completed) return { event: 'completed', buildNumber: completed[1] };
    return null;
}

// Forward upstream build output byte-for-byte without delaying partial lines, and print the full
// build URL immediately once Jenkins reports the build number.
export function createBuildOutputHandler({ jobUrl, verbose = false, write }) {
    const decoder = new StringDecoder('utf8');
    let pendingLine = '';
    let lineOverflowed = false;
    let buildNumber = null;
    let buildUrl = null;
    let printedUrl = false;
    let wroteAfterUrl = false;
    let endedWithNewline = true;

    function emitBuildUrl(number, needsLeadingNewline = false) {
        const url = formatBuildUrl(jobUrl, number);
        if (!url) return;
        buildNumber = number;
        buildUrl = url;
        printedUrl = true;
        wroteAfterUrl = false;
        write(`${needsLeadingNewline ? '\n' : ''}Build URL: ${url}\n`);
        endedWithNewline = true;
    }

    function appendPending(slice) {
        if (printedUrl || lineOverflowed) return;
        pendingLine += decoder.write(slice);
        if (pendingLine.length > MAX_LINE_LENGTH) {
            pendingLine = '';
            lineOverflowed = true;
        }
    }

    return {
        push(chunk) {
            const buffer = Buffer.isBuffer(chunk) ? chunk : Buffer.from(chunk);
            if (!buffer.length) return;
            if (printedUrl) {
                write(buffer);
                wroteAfterUrl = true;
                endedWithNewline = buffer[buffer.length - 1] === 0x0a;
                return;
            }

            let offset = 0;
            while (offset < buffer.length) {
                if (printedUrl) {
                    const rest = buffer.subarray(offset);
                    write(rest);
                    wroteAfterUrl = true;
                    endedWithNewline = rest[rest.length - 1] === 0x0a;
                    break;
                }
                const newlineIndex = buffer.indexOf(0x0a, offset);
                if (newlineIndex < 0) {
                    const tail = buffer.subarray(offset);
                    write(tail);
                    endedWithNewline = false;
                    appendPending(tail);
                    break;
                }
                const lineSlice = buffer.subarray(offset, newlineIndex + 1);
                write(lineSlice);
                endedWithNewline = true;
                if (!lineOverflowed) {
                    const text = pendingLine + decoder.write(buffer.subarray(offset, newlineIndex)) + decoder.end();
                    pendingLine = '';
                    const parsed = parseBuildLine(text);
                    if (parsed) emitBuildUrl(parsed.buildNumber, false);
                } else {
                    decoder.end();
                    pendingLine = '';
                    lineOverflowed = false;
                }
                offset = newlineIndex + 1;
            }
        },

        finish({ signal = null } = {}) {
            if (!printedUrl && !lineOverflowed) {
                const text = pendingLine + decoder.end();
                pendingLine = '';
                const parsed = parseBuildLine(text);
                if (parsed) emitBuildUrl(parsed.buildNumber, !endedWithNewline);
            }
            if (verbose && !signal && buildUrl && wroteAfterUrl) {
                write(`${endedWithNewline ? '' : '\n'}Build URL: ${buildUrl}\n`);
                endedWithNewline = true;
                wroteAfterUrl = false;
            }
            return { buildNumber, buildUrl };
        },
    };
}

export function spawnBuildWithUrl(
    command,
    args,
    { jobUrl, verbose = false, stdout = process.stdout, ...options } = {},
) {
    return new Promise((resolve, reject) => {
        const child = spawn(command, args, { stdio: ['inherit', 'pipe', 'inherit'], windowsHide: true, ...options });
        let draining = false;
        const onDrain = () => {
            draining = false;
            child.stdout.resume();
        };
        const handler = createBuildOutputHandler({
            jobUrl,
            verbose,
            write(chunk) {
                if (stdout.write(chunk) === false && !draining) {
                    draining = true;
                    child.stdout.pause();
                    stdout.once('drain', onDrain);
                }
            },
        });
        child.stdout.on('data', (chunk) => handler.push(chunk));
        child.on('error', (error) => {
            stdout.off?.('drain', onDrain);
            reject(error);
        });
        child.on('close', (code, signal) => {
            stdout.off?.('drain', onDrain);
            const observed = handler.finish({ signal });
            resolve({ code: code ?? 1, signal, ...observed });
        });
    });
}
