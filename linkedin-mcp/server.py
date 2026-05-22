#!/usr/bin/env python3
"""Serveur MCP LinkedIn – Recherche de personnes et envoi de messages directs"""

import os
import json
import asyncio
from typing import Any

from mcp.server.models import InitializationOptions
from mcp.server import NotificationOptions, Server
from mcp.types import Tool, TextContent
import mcp.server.stdio
from linkedin_api import Linkedin

server = Server("linkedin-mcp")

_client: Linkedin | None = None


def get_client() -> Linkedin:
    global _client
    if _client is None:
        email = os.environ.get("LINKEDIN_EMAIL")
        password = os.environ.get("LINKEDIN_PASSWORD")
        if not email or not password:
            raise RuntimeError(
                "Variables d'environnement LINKEDIN_EMAIL et LINKEDIN_PASSWORD requises"
            )
        _client = Linkedin(email, password)
    return _client


@server.list_tools()
async def list_tools() -> list[Tool]:
    return [
        Tool(
            name="search_people",
            description=(
                "Rechercher des personnes sur LinkedIn par mots-clés. "
                "Retourne nom, titre, lieu, public_id et urn_id (nécessaire pour envoyer un message)."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "keywords": {
                        "type": "string",
                        "description": "Mots-clés : nom, titre de poste, entreprise…",
                    },
                    "limit": {
                        "type": "integer",
                        "description": "Nombre maximum de résultats (défaut 10, max 50)",
                        "default": 10,
                    },
                    "title": {
                        "type": "string",
                        "description": "Filtrer par titre de poste (ex: 'Directeur informatique')",
                    },
                    "company": {
                        "type": "string",
                        "description": "Filtrer par entreprise actuelle",
                    },
                    "network_depth": {
                        "type": "string",
                        "description": "Profondeur réseau : 'F' (1er degré), 'S' (2ème degré), 'O' (hors réseau). Défaut: tous",
                        "default": "ALL",
                    },
                },
                "required": ["keywords"],
            },
        ),
        Tool(
            name="get_profile",
            description=(
                "Obtenir le profil détaillé d'une personne LinkedIn "
                "(expériences, formations, résumé, compétences)."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "public_id": {
                        "type": "string",
                        "description": "ID public LinkedIn, visible dans l'URL : linkedin.com/in/<public_id>",
                    },
                },
                "required": ["public_id"],
            },
        ),
        Tool(
            name="send_message",
            description=(
                "Envoyer un message direct à une personne sur LinkedIn. "
                "Utilise le urn_id retourné par search_people ou get_profile."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "urn_id": {
                        "type": "string",
                        "description": "URN de la personne (champ 'urn_id' dans les résultats de recherche)",
                    },
                    "message": {
                        "type": "string",
                        "description": "Texte du message à envoyer",
                    },
                },
                "required": ["urn_id", "message"],
            },
        ),
        Tool(
            name="get_conversations",
            description="Lister les conversations LinkedIn récentes (boîte de réception).",
            inputSchema={
                "type": "object",
                "properties": {
                    "limit": {
                        "type": "integer",
                        "description": "Nombre de conversations à récupérer (défaut 20)",
                        "default": 20,
                    },
                },
            },
        ),
        Tool(
            name="get_contact_info",
            description="Obtenir les informations de contact d'un profil (email, téléphone, sites web – si partagés).",
            inputSchema={
                "type": "object",
                "properties": {
                    "public_id": {
                        "type": "string",
                        "description": "ID public LinkedIn",
                    },
                },
                "required": ["public_id"],
            },
        ),
    ]


@server.call_tool()
async def call_tool(name: str, arguments: dict[str, Any]) -> list[TextContent]:
    client = get_client()

    # ── search_people ──────────────────────────────────────────────────────────
    if name == "search_people":
        keywords = arguments["keywords"]
        limit = int(arguments.get("limit", 10))
        title = arguments.get("title")
        company = arguments.get("company")
        network_depth = arguments.get("network_depth", "ALL")

        params: dict[str, Any] = {"keywords": keywords, "limit": limit}
        if title:
            params["title"] = title
        if company:
            params["current_company"] = [company]
        if network_depth != "ALL":
            params["network_depths"] = [network_depth]
        else:
            params["network_depths"] = ["F", "S", "O"]

        results = client.search_people(**params)

        output = []
        for p in results[:limit]:
            first = p.get("firstName", "")
            last = p.get("lastName", "")
            output.append(
                {
                    "nom": f"{first} {last}".strip() or "N/A",
                    "titre": p.get("headline", ""),
                    "lieu": p.get("subline", ""),
                    "public_id": p.get("public_id", ""),
                    "urn_id": p.get("urn_id", ""),
                    "url": (
                        f"https://linkedin.com/in/{p['public_id']}"
                        if p.get("public_id")
                        else ""
                    ),
                }
            )

        return [
            TextContent(
                type="text",
                text=json.dumps(output, ensure_ascii=False, indent=2),
            )
        ]

    # ── get_profile ────────────────────────────────────────────────────────────
    elif name == "get_profile":
        public_id = arguments["public_id"]
        p = client.get_profile(public_id)

        result = {
            "nom": f"{p.get('firstName', '')} {p.get('lastName', '')}".strip(),
            "titre": p.get("headline", ""),
            "résumé": p.get("summary", ""),
            "lieu": p.get("locationName", ""),
            "secteur": p.get("industryName", ""),
            "urn_id": p.get("profile_id", ""),
            "url": f"https://linkedin.com/in/{public_id}",
            "expériences": [],
            "formations": [],
            "compétences": [],
        }

        for exp in p.get("experience", [])[:8]:
            titre = exp.get("title", "")
            company = exp.get("companyName", "")
            result["expériences"].append(f"{titre} @ {company}" if company else titre)

        for edu in p.get("education", [])[:5]:
            school = edu.get("schoolName", "")
            degree = edu.get("degreeName", "")
            result["formations"].append(f"{degree} – {school}" if degree else school)

        skills = client.get_profile_skills(public_id)
        result["compétences"] = [s.get("name", "") for s in skills[:15] if s.get("name")]

        return [
            TextContent(
                type="text",
                text=json.dumps(result, ensure_ascii=False, indent=2),
            )
        ]

    # ── send_message ───────────────────────────────────────────────────────────
    elif name == "send_message":
        urn_id = arguments["urn_id"]
        message = arguments["message"]

        # linkedin-api attend un URN complet
        profile_urn = (
            urn_id
            if urn_id.startswith("urn:li:fsd_profile:")
            else f"urn:li:fsd_profile:{urn_id}"
        )

        client.send_message(message_body=message, recipients=[profile_urn])

        return [TextContent(type="text", text="✅ Message envoyé avec succès !")]

    # ── get_conversations ──────────────────────────────────────────────────────
    elif name == "get_conversations":
        limit = int(arguments.get("limit", 20))
        data = client.get_conversations()
        elements = data.get("elements", [])[:limit]

        output = []
        for conv in elements:
            participants = []
            for part in conv.get("participants", []):
                member = part.get(
                    "com.linkedin.voyager.messaging.MessagingMember", {}
                )
                mini = member.get("miniProfile", {})
                name = f"{mini.get('firstName', '')} {mini.get('lastName', '')}".strip()
                pub_id = mini.get("publicIdentifier", "")
                if name:
                    participants.append({"nom": name, "public_id": pub_id})

            last_msg = ""
            events = conv.get("events", [])
            if events:
                msg_event = events[0].get("eventContent", {}).get(
                    "com.linkedin.voyager.messaging.event.MessageEvent", {}
                )
                last_msg = msg_event.get("body", "")[:150]

            output.append(
                {
                    "participants": participants,
                    "dernier_message": last_msg,
                    "non_lu": conv.get("unreadCount", 0) > 0,
                }
            )

        return [
            TextContent(
                type="text",
                text=json.dumps(output, ensure_ascii=False, indent=2),
            )
        ]

    # ── get_contact_info ───────────────────────────────────────────────────────
    elif name == "get_contact_info":
        public_id = arguments["public_id"]
        info = client.get_profile_contact_info(public_id)

        result = {
            "email": info.get("email_address") or "Non disponible",
            "téléphones": info.get("phone_numbers", []),
            "twitter": info.get("twitter", ""),
            "sites_web": [
                w.get("url", "") for w in info.get("websites", []) if w.get("url")
            ],
            "naissance": info.get("birth_date", ""),
        }

        return [
            TextContent(
                type="text",
                text=json.dumps(result, ensure_ascii=False, indent=2),
            )
        ]

    raise ValueError(f"Outil inconnu : {name}")


async def main() -> None:
    async with mcp.server.stdio.stdio_server() as (read_stream, write_stream):
        await server.run(
            read_stream,
            write_stream,
            InitializationOptions(
                server_name="linkedin-mcp",
                server_version="1.0.0",
                capabilities=server.get_capabilities(
                    notification_options=NotificationOptions(),
                    experimental_capabilities={},
                ),
            ),
        )


if __name__ == "__main__":
    asyncio.run(main())
