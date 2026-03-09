const https = require('https');
const http = require('http');
const fs = require('fs');
const readline = require('readline');

// Polyfill/helper for fetching
function fetchUrl(url) {
    return new Promise((resolve, reject) => {
        const client = url.startsWith('https') ? https : http;
        const req = client.get(url, { headers: { 'User-Agent': 'Mozilla/5.0' } }, (res) => {
            if (res.statusCode >= 300 && res.statusCode < 400 && res.headers.location) {
                resolve(fetchUrl(res.headers.location));
                return;
            }
            if (res.statusCode !== 200) {
                reject(new Error(`Failed to fetch ${url}: ${res.statusCode}`));
                return;
            }
            let data = '';
            res.on('data', chunk => data += chunk);
            res.on('end', () => resolve(data));
        });
        req.on('error', reject);
        req.setTimeout(5000, () => {
            req.abort();
            reject(new Error(`Timeout fetching ${url}`));
        });
    });
}

function extractContactInfo(rssText, description) {
    let email = '';
    let website = '';
    let sns = '';

    // Extract Email from RSS
    const emailMatch = rssText.match(/<itunes:email>([^<]+)<\/itunes:email>/i);
    if (emailMatch && emailMatch[1].includes('@')) {
        email = emailMatch[1].trim();
    }

    // Extract website from RSS link tag right under channel
    const channelMatch = rssText.match(/<channel>([\s\S]*?)<item>/i);
    if (channelMatch) {
        const linkMatch = channelMatch[1].match(/<link>([^<]+)<\/link>/i);
        if (linkMatch) {
            const l = linkMatch[1].trim();
            if (l.startsWith('http') && !l.includes('apple.com') && !l.includes('spotify.com') && !l.includes('anchor.fm')) {
                website = l;
            }
        }
    }

    // Look for SNS in description or RSS
    const textToSearch = (description + " " + rssText.substring(0, 5000)).toLowerCase();

    // X (Twitter)
    const twitterMatch = textToSearch.match(/twitter\.com\/([a-zA-Z0-9_]+)/i) ||
        textToSearch.match(/x\.com\/([a-zA-Z0-9_]+)/i);
    if (twitterMatch) sns = `https://x.com/${twitterMatch[1]}`;

    // Instagram
    const instaMatch = textToSearch.match(/instagram\.com\/([a-zA-Z0-9_.]+)/i);
    if (instaMatch && !sns) sns = `https://instagram.com/${instaMatch[1]}`;

    return { email, website, sns };
}

async function searchApplePodcasts(term) {
    const encodedTerm = encodeURIComponent(term);
    const url = `https://itunes.apple.com/search?term=${encodedTerm}&country=JP&media=podcast&limit=200`;
    try {
        const jsonStr = await fetchUrl(url);
        return JSON.parse(jsonStr).results;
    } catch (e) {
        console.error(`Error searching for ${term}:`, e.message);
        return [];
    }
}

function delay(ms) {
    return new Promise(resolve => setTimeout(resolve, ms));
}

async function run() {
    console.log("Starting Podcast extraction...");
    let results = [];
    const searchTerms = ['ビジネス', 'マーケティング', '起業', 'フリーランス', '副業'];

    let allPodcasts = new Map();

    for (const term of searchTerms) {
        console.log(`Searching Apple Podcasts for: ${term}`);
        const podcasts = await searchApplePodcasts(term);
        for (const p of podcasts) {
            allPodcasts.set(p.collectionId, p);
        }
    }

    console.log(`Found ${allPodcasts.size} unique podcasts. Processing...`);

    // Convert to array
    const podcastList = Array.from(allPodcasts.values());

    // CSV Header
    let csvContent = "No,番組名,ホスト名/屋号,プラットフォーム,番組URL,ジャンル,サイト/お問い合わせURL,メールアドレス,SNSリンク(X/Insta)\n";
    let count = 0;

    for (let i = 0; i < podcastList.length; i++) {
        if (count >= 100) break;

        const p = podcastList[i];
        const genre = p.primaryGenreName || 'ビジネス';
        const artist = p.artistName || '';
        const title = p.collectionName || '';

        // Skip obvious large companies/media
        const skipKeywords = ['NHK', 'TBS', '日経', '読売', '朝日', 'J-WAVE', 'ニッポン放送', 'TOKYO FM', '文化放送'];
        if (skipKeywords.some(k => artist.includes(k) || title.includes(k))) {
            continue;
        }

        if (!p.feedUrl) continue;

        try {
            const rssText = await fetchUrl(p.feedUrl);
            const { email, website, sns } = extractContactInfo(rssText, p.collectionName);

            // IF we found ANY contact info
            if (email || website || sns) {
                count++;

                // escape csv fields
                const eTitle = `"${title.replace(/"/g, '""')}"`;
                const eArtist = `"${artist.replace(/"/g, '""')}"`;
                const eGenre = `"${genre.replace(/"/g, '""')}"`;
                const url = p.collectionViewUrl;

                csvContent += `${count},${eTitle},${eArtist},Apple Podcasts,${url},${eGenre},${website},${email},${sns}\n`;

                if (count % 10 === 0) {
                    console.log(`Successfully extracted ${count} high-quality leads...`);
                }
            }
        } catch (e) {
            // ignore fetch errors for individual RSS
        }

        await delay(100); // Be nice to servers
    }

    fs.writeFileSync('c:/Users/asabe/podcast/sales_list_v2.csv', csvContent, 'utf8');
    console.log(`\nDONE! Saved ${count} leads with verified contact info to sales_list_v2.csv.`);
}

run();
