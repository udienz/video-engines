import React from "react";

type Word = { word: string; keyword?: boolean; active?: boolean; outgoing?: boolean; highlightOpacity?: number };

export const Caption = ({ words, fontSize = "clamp(32px, 4.5vw, 54px)" }: { words: Word[]; fontSize?: number | string }) => (
    <div style={{
        color: "#ffffff", fontFamily: '"DejaVu Sans", "Noto Sans", Arial, sans-serif',
        fontSize, fontWeight: 700, lineHeight: 1.28, textAlign: "center",
        maxHeight: "2.56em", overflow: "hidden", overflowWrap: "anywhere",
        textShadow: "0 1px 2px rgba(0,0,0,.45)",
    }}>
        <span style={{
            backgroundColor: "rgba(8,14,26,.82)", borderRadius: 14, padding: ".12em .32em",
            boxDecorationBreak: "clone", WebkitBoxDecorationBreak: "clone",
        }}>
            {words.map((item, index) => {
                const opacity = item.highlightOpacity ?? 0;
                const color = opacity < 0.5 ? "#ffffff" : "#191919";
                const background = opacity > 0 ? `rgba(250,204,21,${opacity})` : "transparent";
                return <React.Fragment key={`${index}-${item.word}`}>
                    <span style={{
                        color: item.keyword || item.outgoing ? color : "#ffffff",
                        backgroundColor: item.keyword || item.outgoing ? background : "transparent",
                        borderRadius: ".28em", padding: ".04em .1em",
                    }}>{item.word}</span>{index < words.length - 1 ? " " : ""}
                </React.Fragment>;
            })}
        </span>
    </div>
);
