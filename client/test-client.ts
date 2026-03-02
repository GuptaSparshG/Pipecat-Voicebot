import { Participant } from './protocol/message';
import WebSocket from "ws";
import { getPort } from "./common/environment-variables";

interface AudioMessage {
  id: string;
  version: string;
  seq: number;
  serverseq: number;
  type: string;
  parameters: any;
  participant: any
}

export interface TestConfig {
  url?: string;
  apiKey?: string;
  duration?: number;
  systemPrompt?: string;
  sessionId?: string;
  organizationId?: string;
  correlationId?: string;
  apiSecret?: string;
}

export interface TestResult {
  success: boolean;
  connection: boolean;
  handshake: boolean;
  audioReceived: boolean;
  transcriptsReceived: boolean;
  stats: {
    messagesReceived: number;
    audioChunksReceived: number;
    totalAudioBytes: number;
    audioChunksSent: number;
    duration: number;
  };
  transcripts: string[];
  messageTypes: string[];
}

export class AudioTester {
  private ws: WebSocket | null = null;
  private audioReceived: Buffer[] = [];
  private messagesReceived: AudioMessage[] = [];
  private chunksSent = 0;
  private readonly config: Required<TestConfig>;

  constructor(config: TestConfig = {}) {
    this.config = {
      url: config.url ?? `ws://localhost:${getPort()}`,
      apiKey: config.apiKey ?? process.env.GENESYS_API_KEY ?? "",
      duration: config.duration ?? 3000,
      systemPrompt: config.systemPrompt ?? "You are a test assistant. Say hello and ask how you can help.",
      sessionId: config.sessionId ?? `test-session-${Date.now()}`,
      organizationId: config.organizationId ?? "test-org-456",
      correlationId: config.correlationId ?? `test-corr-${Date.now()}`,
      apiSecret: config.apiSecret ?? process.env.GENESYS_API_SECRET ?? "",
    };
  }

  run(): Promise<TestResult> {
    return new Promise((resolve, reject) => {
      const timeout = setTimeout(() => {
        this.ws?.close();
        resolve(this.buildResult());
      }, this.config.duration + 10000);

      this.ws = new WebSocket(this.config.url, {
        headers: {
          // "X-API-KEY": this.config.apiKey,
          "x-api-key": this.config.apiKey,
          // "audiohook-session-id": this.config.sessionId,
          // "audiohook-organization-id": this.config.organizationId,
          // "audiohook-correlation-id": this.config.correlationId,
          "x-api-secret": this.config.apiSecret,
        },
      });

      this.ws.on("open", () => {
        this.sendOpenMessage();
      });

      this.ws.on("message", (data: WebSocket.RawData) => {
        if (typeof data === "string" || data.toString().startsWith("{")) {
          const message = JSON.parse(data.toString()) as AudioMessage;
          this.messagesReceived.push(message);

          if (message.type === "opened") {
            setTimeout(() => this.startAudioStream(), 1000);
          }

          if (
            message.type === "event" &&
            message.parameters?.entities?.[0]?.type === "transcript"
          ) {
            const transcript =
              message.parameters.entities[0].data.alternatives[0]
                .interpretations[0].transcript;
            console.log(`TRANSCRIPT: "${transcript}"`);
          }
        } else {
          this.audioReceived.push(data as Buffer);
        }
      });

      this.ws.on("close", () => {
        clearTimeout(timeout);
        resolve(this.buildResult());
      });

      this.ws.on("error", (error: Error) => {
        clearTimeout(timeout);
        reject(error);
      });
    });
  }

  private sendOpenMessage() {
    const openMsg: AudioMessage = {
      id: this.config.sessionId,
      version: "2",
      seq: 1,
      serverseq: 0,
      type: "open",
      participant: {
        ani: "+919111111111",
        dnis: "+911206954506"
      },
      parameters: {
        conversationId: `test-conversation-${Date.now()}`,
        media: [
          {
            format: "PCMU",
            rate: 8000,
            channels: ["customer", "agent"],
          },
        ],
        inputVariables: {
          systemPrompt: this.config.systemPrompt,
        },
      },
    };

    this.ws?.send(JSON.stringify(openMsg));
  }

  private startAudioStream() {
    const chunkSize = 160;
    const chunksPerSecond = 50;
    const totalChunks = (this.config.duration / 1000) * chunksPerSecond;

    const audioInterval = setInterval(() => {
      if (this.chunksSent >= totalChunks) {
        clearInterval(audioInterval);
        setTimeout(() => this.ws?.close(), 2000);
        return;
      }

      const audioChunk = Buffer.alloc(chunkSize);
      for (let i = 0; i < chunkSize; i++) {
        const sample = Math.sin((this.chunksSent * chunkSize + i) * 0.1) * 50 + 128;
        audioChunk[i] = Math.floor(sample);
      }

      this.ws?.send(audioChunk);
      this.chunksSent++;
    }, 20);
  }

  private buildResult(): TestResult {
    const totalAudioBytes = this.audioReceived.reduce(
      (sum, chunk) => sum + chunk.length,
      0
    );

    const transcripts = this.messagesReceived
      .filter(
        (m) =>
          m.type === "event" &&
          m.parameters?.entities?.[0]?.type === "transcript"
      )
      .map(
        (m) =>
          m.parameters.entities[0].data.alternatives[0].interpretations[0]
            .transcript
      );

    const connection = this.messagesReceived.length > 0;
    const handshake = this.messagesReceived.some((m) => m.type === "opened");
    const audioReceived = this.audioReceived.length > 0;

    return {
      success: connection && handshake,
      connection,
      handshake,
      audioReceived,
      transcriptsReceived: transcripts.length > 0,
      stats: {
        messagesReceived: this.messagesReceived.length,
        audioChunksReceived: this.audioReceived.length,
        totalAudioBytes,
        audioChunksSent: this.chunksSent,
        duration: this.config.duration,
      },
      transcripts,
      messageTypes: this.messagesReceived.map((m) => m.type),
    };
  }
}

// CLI mode: run directly with `ts-node src/test-client.ts`
if (require.main === module) {
  console.log("Starting Audio Connector Test");
  console.log("================================");

  const tester = new AudioTester({
    // url: "wss://audioconnector.prod.aionos.ai",
    // url: "wss://audioconnector.dev.aeks.whilter.ai",
    // url: "ws://localhost:8080",
    // url: "wss://audiohook.vm.whilter.ai",
    // url: "wss://api.bluemachines.ai/stream/audio",
    url: "wss://prod.pvb6e.aionos.ai/intelliconverse/tel:+911206954506",
    // apiKey: "5e884898da28047151d0e56f8dc6292773603d0d6aabbdd62a11ef721d1542d8",
    apiKey: "34Hf5j0kUB5QUDFqTE7iOwmtheAZVTfp7celYZXFEWw",
    apiSecret: "bVlhm3KzV1vFSPnv561lM1CYD_3WgKbEuW_LNYkgmj3kSHQbq8k-veReyxdxELO9PsTZZeEKwnWkKN2k8s81pA"
  });

  tester
    .run()
    .then((result) => {
      console.log("\nTEST RESULTS:");
      console.log("================");
      console.log(JSON.stringify(result, null, 2));
      process.exit(0);
    })
    .catch((err) => {
      console.error("Test failed:", err.message);
      process.exit(1);
    });

  setTimeout(() => {
    console.log("\nTest timeout - closing...");
    process.exit(0);
  }, 30000);
}
