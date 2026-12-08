import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { chmod, mkdtemp, rm, writeFile } from 'node:fs/promises';
import http from 'node:http';
import os from 'node:os';
import path from 'node:path';
import test from 'node:test';
import { fileURLToPath } from 'node:url';

import { createBuildOutputHandler, formatBuildUrl, parseBuildLine } from '../scripts/lib/build-output.mjs';

const packageDir = path.dirname(path.dirname(fileURLToPath(import.meta.url)));
const entryScript = path.join(packageDir, 'scripts', 'jenkins.mjs');

function runNode(args, env = {}) {
    return new Promise((resolve, reject) => {
        const child = spawn(process.execPath, args, {
            stdio: ['ignore', 'pipe', 'pipe'],
            windowsHide: true,
            env: { ...process.env, JENKINS_SKILL_PROFILE: undefined, ...env },
        });
        let stdout = '';
        let stderr = '';
        child.stdout.on('data', (chunk) => {
            stdout += chunk;
        });
        child.stderr.on('data', (chunk) => {
            stderr += chunk;
        });
        child.on('error', reject);
        child.on('close', (code, signal) => resolve({ code, signal, stdout, stderr }));
    });
}

async function createBuildFixture(t, { launcherSource, jobOverrides = {} }) {
    const tempDir = await mkdtemp(path.join(os.tmpdir(), 'jenkins-build-url-test-'));
    const authPath = path.join(tempDir, 'auth');
    const configPath = path.join(tempDir, 'config.json');
    const launcherPath = path.join(tempDir, 'fake-cli');
    await writeFile(authPath, 'test-user:test-token', { mode: 0o600 });
    if (process.platform !== 'win32') await chmod(authPath, 0o600);
    await writeFile(launcherPath, launcherSource, { mode: 0o700 });

    let controllerUrl;
    const server = http.createServer((request, response) => {
        if (!request.url?.startsWith('/job/Folder/job/Build/api/json?')) {
            response.writeHead(404).end();
            return;
        }
        response.writeHead(200, { 'content-type': 'application/json' });
        response.end(
            JSON.stringify({
                name: 'Build',
                url: `${controllerUrl}/job/Folder/job/Build/`,
                buildable: true,
                inQueue: false,
                nextBuildNumber: 42,
                property: [
                    {
                        parameterDefinitions: [
                            {
                                name: 'BRANCH',
                                type: 'StringParameterDefinition',
                                defaultParameterValue: { value: 'main' },
                            },
                        ],
                    },
                ],
                ...jobOverrides,
            }),
        );
    });
    await new Promise((resolve, reject) => {
        server.once('error', reject);
        server.listen(0, '127.0.0.1', resolve);
    });
    controllerUrl = `http://127.0.0.1:${server.address().port}`;

    await writeFile(
        configPath,
        JSON.stringify({
            url: controllerUrl,
            transport: 'webSocket',
            command: launcherPath,
            auth: { provider: 'file', path: authPath },
        }),
        { mode: 0o600 },
    );

    t.after(async () => {
        await new Promise((resolve) => server.close(resolve));
        await rm(tempDir, { recursive: true, force: true });
    });

    return { configPath, controllerUrl };
}

test('formatBuildUrl normalizes job URLs and validates build numbers', () => {
    assert.equal(
        formatBuildUrl('https://jenkins.example.com/job/platform-build-deploy/', 123),
        'https://jenkins.example.com/job/platform-build-deploy/123/',
    );
    assert.equal(
        formatBuildUrl('https://jenkins.example.com/job/Org/job/release%252F26.12', '42'),
        'https://jenkins.example.com/job/Org/job/release%252F26.12/42/',
    );
    assert.equal(formatBuildUrl('https://jenkins.example.com/job/a/', 0), null);
    assert.equal(formatBuildUrl('https://jenkins.example.com/job/a/', 'abc'), null);
    assert.equal(formatBuildUrl('', 12), null);
});

test('parseBuildLine extracts build numbers from Jenkins CLI follow lines only', () => {
    assert.deepEqual(parseBuildLine('Started platform-build-deploy #123'), {
        event: 'started',
        buildNumber: '123',
    });
    assert.deepEqual(parseBuildLine('Started Folder » Build #42\r'), {
        event: 'started',
        buildNumber: '42',
    });
    assert.deepEqual(parseBuildLine('Started deploy PR #99 #123'), {
        event: 'started',
        buildNumber: '123',
    });
    assert.deepEqual(parseBuildLine('Started #7'), {
        event: 'started',
        buildNumber: '7',
    });
    assert.deepEqual(parseBuildLine('Completed platform-build-deploy #123 : SUCCESS'), {
        event: 'completed',
        buildNumber: '123',
    });
    assert.deepEqual(parseBuildLine('Completed Folder » Build #42 : NOT_BUILT'), {
        event: 'completed',
        buildNumber: '42',
    });
    for (const line of [
        'Started by user alice',
        'Started by upstream project "foo" build number 42',
        'Started platform-build-deploy #0',
        '  Started platform-build-deploy #123',
        'Completed platform-build-deploy #123 : unknown',
    ]) {
        assert.equal(parseBuildLine(line), null, line);
    }
});

test('output handler emits Build URL immediately on Started and preserves split UTF-8 chunks', () => {
    const writes = [];
    const handler = createBuildOutputHandler({
        jobUrl: 'https://jenkins.example.com/job/Folder/job/Build/',
        write(chunk) {
            writes.push(Buffer.isBuffer(chunk) ? Buffer.from(chunk) : Buffer.from(chunk, 'utf8'));
        },
    });

    // Split across the two UTF-8 bytes of '»' (0xc2 0xbb).
    const first = Buffer.concat([Buffer.from('Started Folder '), Buffer.from([0xc2])]);
    const second = Buffer.concat([
        Buffer.from([0xbb]),
        Buffer.from(' Build #43\nCompleted Folder » Build #43 : SUCCESS\n'),
    ]);
    handler.push(first);
    assert.equal(writes.length, 1, 'partial chunk should forward immediately without buffering');
    handler.push(second);
    const observed = handler.finish();

    assert.deepEqual(observed, {
        buildNumber: '43',
        buildUrl: 'https://jenkins.example.com/job/Folder/job/Build/43/',
    });
    assert.equal(
        Buffer.concat(writes).toString('utf8'),
        [
            'Started Folder » Build #43',
            'Build URL: https://jenkins.example.com/job/Folder/job/Build/43/',
            'Completed Folder » Build #43 : SUCCESS',
            '',
        ].join('\n'),
    );
});

test('output handler handles verbose logs, downstream Started lines, fallback Completed, EOF, and long lines', () => {
    const verboseChunks = [];
    const verboseHandler = createBuildOutputHandler({
        jobUrl: 'https://jenkins.example.com/job/deploy/',
        verbose: true,
        write(chunk) {
            verboseChunks.push(Buffer.isBuffer(chunk) ? chunk.toString('utf8') : chunk);
        },
    });
    verboseHandler.push('Started deploy #88\n');
    verboseHandler.push('Started downstream-job #999\n');
    verboseHandler.push('Completed deploy #88 - custom-name : FAILURE\n');
    verboseHandler.finish();
    assert.equal(
        verboseChunks.join(''),
        [
            'Started deploy #88',
            'Build URL: https://jenkins.example.com/job/deploy/88/',
            'Started downstream-job #999',
            'Completed deploy #88 - custom-name : FAILURE',
            'Build URL: https://jenkins.example.com/job/deploy/88/',
            '',
        ].join('\n'),
    );

    const interruptedChunks = [];
    const interruptedHandler = createBuildOutputHandler({
        jobUrl: 'https://jenkins.example.com/job/deploy/',
        verbose: true,
        write(chunk) {
            interruptedChunks.push(Buffer.isBuffer(chunk) ? chunk.toString('utf8') : chunk);
        },
    });
    interruptedHandler.push('Started deploy #89\nlog line\n');
    interruptedHandler.finish({ signal: 'SIGINT' });
    assert.equal(
        interruptedChunks.join(''),
        ['Started deploy #89', 'Build URL: https://jenkins.example.com/job/deploy/89/', 'log line', ''].join('\n'),
    );

    const eofChunks = [];
    const eofHandler = createBuildOutputHandler({
        jobUrl: 'https://jenkins.example.com/job/deploy/',
        write(chunk) {
            eofChunks.push(Buffer.isBuffer(chunk) ? chunk.toString('utf8') : chunk);
        },
    });
    eofHandler.push(`${'x'.repeat(5000)}\nCompleted deploy #91 : SUCCESS`);
    eofHandler.finish();
    assert.match(
        eofChunks.join(''),
        /\nCompleted deploy #91 : SUCCESS\nBuild URL: https:\/\/jenkins\.example\.com\/job\/deploy\/91\/\n$/,
    );
});

test(
    'build --follow prints the full build URL from the actual started build number',
    { skip: process.platform === 'win32' },
    async (t) => {
        const fixture = await createBuildFixture(t, {
            launcherSource: `#!/usr/bin/env node
process.stdout.write('Started Folder » Build #43\\n');
setTimeout(() => {
    process.stdout.write('Completed Folder » Build #43 : SUCCESS\\n');
}, 20);
`,
        });

        const result = await runNode([
            entryScript,
            '--config',
            fixture.configPath,
            'build',
            'Folder/Build',
            '--param',
            'BRANCH=release',
            '--follow',
            '--yes',
        ]);

        assert.equal(result.code, 0, result.stderr);
        const buildUrl = `${fixture.controllerUrl}/job/Folder/job/Build/43/`;
        const lines = result.stdout.trim().split('\n');
        assert.deepEqual(lines.slice(-3), [
            'Started Folder » Build #43',
            `Build URL: ${buildUrl}`,
            'Completed Folder » Build #43 : SUCCESS',
        ]);
    },
);

test(
    'build --follow --verbose prints Build URL on start and completion and preserves failure exit code',
    { skip: process.platform === 'win32' },
    async (t) => {
        const fixture = await createBuildFixture(t, {
            launcherSource: `#!/usr/bin/env node
process.stdout.write('Started Folder » Build #45\\n');
process.stdout.write('Started downstream-job #99\\n');
process.stdout.write('Completed Folder » Build #45 : FAILURE\\n');
process.exit(5);
`,
        });

        const result = await runNode([
            entryScript,
            '--config',
            fixture.configPath,
            'build',
            'Folder/Build',
            '--follow',
            '--verbose',
            '--yes',
        ]);

        assert.equal(result.code, 5, result.stderr);
        const buildUrl = `${fixture.controllerUrl}/job/Folder/job/Build/45/`;
        const lines = result.stdout.trim().split('\n');
        assert.deepEqual(lines.slice(-5), [
            'Started Folder » Build #45',
            `Build URL: ${buildUrl}`,
            'Started downstream-job #99',
            'Completed Folder » Build #45 : FAILURE',
            `Build URL: ${buildUrl}`,
        ]);
        assert.doesNotMatch(result.stdout, /\/99\//);
    },
);

test(
    'non-follow build passes -w to wait for start and prints the actual full build URL',
    { skip: process.platform === 'win32' },
    async (t) => {
        const started = await createBuildFixture(t, {
            launcherSource: `#!/usr/bin/env node
const args = process.argv.slice(2);
if (!args.includes('-w') || args.includes('-f')) {
    process.stderr.write('Expected -w without -f, got ' + JSON.stringify(args) + '\\n');
    process.exit(99);
}
process.stdout.write('Started Folder » Build #43\\n');
`,
        });
        const ok = await runNode([entryScript, '--config', started.configPath, 'build', 'Folder/Build', '--yes']);
        assert.equal(ok.code, 0, ok.stderr);
        assert.match(ok.stdout, /Mode: wait for start and return/);
        assert.deepEqual(ok.stdout.trim().split('\n').slice(-2), [
            'Started Folder » Build #43',
            `Build URL: ${started.controllerUrl}/job/Folder/job/Build/43/`,
        ]);

        const failing = await createBuildFixture(t, {
            launcherSource: '#!/usr/bin/env node\nprocess.stderr.write("Forbidden\\n");\nprocess.exit(1);\n',
        });
        const failed = await runNode([entryScript, '--config', failing.configPath, 'build', 'Folder/Build', '--yes']);
        assert.equal(failed.code, 1);
        assert.doesNotMatch(failed.stdout, /Build URL:/);
    },
);
