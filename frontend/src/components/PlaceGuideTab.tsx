/**
 * Подкомпонент вкладки «📖 Гид» (`PlaceGuideTab`) для модального окна `PlaceCardModal`.
 * Отвечает за отображение и ручное редактирование файла `places/{slug}.md`,
 * генерацию и дополнение гида через Gemini, а также голосовой плеер TTS (`window.speechSynthesis`).
 */
import React from "react";
import {
  Bot,
  Edit3,
  Loader2,
  Pause,
  Play,
  PlusCircle,
  Sparkles,
  Square,
  Volume2,
} from "lucide-react";
import { SpeechGuideControls } from "../hooks/useSpeechGuide";
import { TranslationDictionary } from "../i18n/translations";
import { isLocalDev } from "../utils/env";
import { MarkdownRenderer } from "./MarkdownRenderer";


export interface PlaceGuideTabProps {
  placeName: string;
  markdown: string;
  onChangeMarkdown: (val: string) => void;
  isEditingMd: boolean;
  onToggleEditMd: () => void;
  onSaveManualMd: () => Promise<void>;
  loadingAi: boolean;
  aiProgressText?: string | null;
  onGenerateAi: (mode: "generate" | "append") => Promise<void>;
  modelUsed?: string | null;
  aiError?: string | null;
  speech: SpeechGuideControls;
  t: TranslationDictionary;
}

/**
 * Отображает панель ИИ-генерации, аудио-гид TTS и редактор/просмотрщик `.md` файла.
 *
 * @param props Свойства `PlaceGuideTabProps`.
 * @returns JSX-элемент вкладки «Гид».
 */
export const PlaceGuideTab: React.FC<PlaceGuideTabProps> = ({
  placeName,
  markdown,
  onChangeMarkdown,
  isEditingMd,
  onToggleEditMd,
  onSaveManualMd,
  loadingAi,
  aiProgressText,
  onGenerateAi,
  modelUsed,
  aiError,
  speech,
  t,
}) => {
  const showModelBadge = isLocalDev() && Boolean(modelUsed);
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2 bg-surface p-2.5 rounded-xl border border-border">
        <div className="flex flex-wrap items-center gap-1.5">
          <button
            type="button"
            disabled={loadingAi}
            onClick={() => onGenerateAi("generate")}
            className="flex items-center gap-1 bg-accent text-primary-foreground px-2.5 py-1.5 rounded-lg text-xs font-semibold"
          >
            {loadingAi ? (
              <Loader2 className="w-3.5 h-3.5 animate-spin" />
            ) : (
              <Sparkles className="w-3.5 h-3.5" />
            )}
            <span>
              {loadingAi
                ? aiProgressText || "Определяем локацию..."
                : t.generateGeminiGuide}
            </span>
          </button>
          <button
            type="button"
            disabled={loadingAi}
            onClick={() => onGenerateAi("append")}
            className="flex items-center gap-1 bg-card hover:bg-muted text-foreground border border-border px-2.5 py-1.5 rounded-lg text-xs font-medium"
          >
            <PlusCircle className="w-3.5 h-3.5 text-primary" />
            <span>{t.enrichGeminiGuide}</span>
          </button>
          <button
            type="button"
            onClick={onToggleEditMd}
            className="flex items-center gap-1 bg-card hover:bg-muted text-foreground border border-border px-2.5 py-1.5 rounded-lg text-xs font-medium"
          >
            <Edit3 className="w-3.5 h-3.5" />
            <span>{t.editManually}</span>
          </button>
        </div>

        <div className="flex items-center gap-1.5">
          {!speech.isPlaying ? (
            <button
              type="button"
              onClick={() => speech.playText(markdown || placeName)}
              className="flex items-center gap-1 bg-card hover:bg-muted text-primary border border-border px-2.5 py-1.5 rounded-lg text-xs font-bold"
            >
              <Volume2 className="w-3.5 h-3.5" />
              <span>{t.listenAudioGuide}</span>
            </button>
          ) : (
            <>
              <button
                type="button"
                onClick={
                  speech.isPaused ? speech.resumeSpeech : speech.pauseSpeech
                }
                className="flex items-center gap-1 bg-card text-primary border border-border px-2 py-1 rounded text-xs"
              >
                {speech.isPaused ? (
                  <Play className="w-3.5 h-3.5" />
                ) : (
                  <Pause className="w-3.5 h-3.5" />
                )}
              </button>
              <button
                type="button"
                onClick={speech.stopSpeech}
                className="flex items-center gap-1 bg-card text-red-500 border border-border px-2 py-1 rounded text-xs"
              >
                <Square className="w-3.5 h-3.5" />
              </button>
            </>
          )}
        </div>
      </div>

      {loadingAi && (
        <div
          role="status"
          aria-live="polite"
          className="bg-surface border border-primary rounded-lg px-3 py-2 text-xs font-semibold text-primary flex items-center justify-between gap-2 animate-pulse"
        >
          <span className="inline-flex items-center gap-1.5">
            <Loader2 className="w-3.5 h-3.5 animate-spin" />
            <span>{aiProgressText || "Определяем локацию... (0 с)"}</span>
          </span>
          <span className="text-[11px] text-muted-foreground font-normal">
            Можно закрыть окно — уведомление придет по готовности
          </span>
        </div>
      )}

      {showModelBadge && (
        <div className="bg-surface border border-border rounded-lg px-3 py-1.5 text-xs font-medium text-primary flex items-center gap-1.5">
          <Bot className="w-3.5 h-3.5 shrink-0" />
          <span>Ответ от модели (Local Dev): {modelUsed}</span>
        </div>
      )}

      {aiError && (
        <div
          role="alert"
          className="bg-surface border border-border rounded-lg px-3 py-2 text-xs text-red-500 whitespace-pre-wrap"
        >
          {aiError}
        </div>
      )}

      {isEditingMd ? (
        <div className="space-y-2">
          <textarea
            rows={10}
            value={markdown}
            onChange={(e) => onChangeMarkdown(e.target.value)}
            className="w-full bg-surface text-foreground border border-border rounded-xl p-3 text-xs font-mono"
          />
          <button
            type="button"
            onClick={onSaveManualMd}
            className="bg-accent text-primary-foreground px-4 py-1.5 rounded-lg text-xs font-semibold"
          >
            Сохранить .md файл
          </button>
        </div>
      ) : (
        <div className="bg-surface border border-border rounded-xl p-3 text-xs leading-relaxed">
          {markdown && markdown.trim() ? (
            <MarkdownRenderer content={markdown} />
          ) : (
            "Гид пока пуст. Нажмите «Сгенерировать живой гид через Gemini»!"
          )}
        </div>
      )}

    </div>
  );
};
