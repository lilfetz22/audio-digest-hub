export type Json =
  | string
  | number
  | boolean
  | null
  | { [key: string]: Json | undefined }
  | Json[]

export type Database = {
  public: {
    Tables: {
      api_keys: {
        Row: {
          created_at: string
          id: string
          key_hash: string
          last_used_at: string | null
          name: string | null
          user_id: string
        }
        Insert: {
          created_at?: string
          id?: string
          key_hash: string
          last_used_at?: string | null
          name?: string | null
          user_id: string
        }
        Update: {
          created_at?: string
          id?: string
          key_hash?: string
          last_used_at?: string | null
          name?: string | null
          user_id?: string
        }
        Relationships: []
      }
      audiobooks: {
        Row: {
          chapters_json: Json | null
          created_at: string
          duration_seconds: number
          id: string
          last_playback_position_seconds: number | null
          storage_path: string
          title: string
          user_id: string
        }
        Insert: {
          chapters_json?: Json | null
          created_at?: string
          duration_seconds: number
          id?: string
          last_playback_position_seconds?: number | null
          storage_path: string
          title: string
          user_id: string
        }
        Update: {
          chapters_json?: Json | null
          created_at?: string
          duration_seconds?: number
          id?: string
          last_playback_position_seconds?: number | null
          storage_path?: string
          title?: string
          user_id?: string
        }
        Relationships: []
      }
      newsletter_sources: {
        Row: {
          created_at: string
          custom_name: string
          id: string
          sender_email: string
          user_id: string
        }
        Insert: {
          created_at?: string
          custom_name: string
          id?: string
          sender_email: string
          user_id: string
        }
        Update: {
          created_at?: string
          custom_name?: string
          id?: string
          sender_email?: string
          user_id?: string
        }
        Relationships: []
      }
      paper_triage: {
        Row: {
          created_at: string
          focus_tags: string[]
          id: string
          learned_at: string | null
          note_mechanism: string | null
          note_problem: string | null
          note_so_what: string | null
          paper_date: string
          paper_url: string
          status: string
          teach_exec: string | null
          teach_technical: string | null
          tier: string
          title: string
          updated_at: string
          user_id: string
        }
        Insert: {
          created_at?: string
          focus_tags?: string[]
          id?: string
          learned_at?: string | null
          note_mechanism?: string | null
          note_problem?: string | null
          note_so_what?: string | null
          paper_date: string
          paper_url: string
          status: string
          teach_exec?: string | null
          teach_technical?: string | null
          tier: string
          title: string
          updated_at?: string
          user_id: string
        }
        Update: {
          created_at?: string
          focus_tags?: string[]
          id?: string
          learned_at?: string | null
          note_mechanism?: string | null
          note_problem?: string | null
          note_so_what?: string | null
          paper_date?: string
          paper_url?: string
          status?: string
          teach_exec?: string | null
          teach_technical?: string | null
          tier?: string
          title?: string
          updated_at?: string
          user_id?: string
        }
        Relationships: []
      }
      paper_triage_themes: {
        Row: {
          theme_id: string
          triage_id: string
        }
        Insert: {
          theme_id: string
          triage_id: string
        }
        Update: {
          theme_id?: string
          triage_id?: string
        }
        Relationships: [
          {
            foreignKeyName: "paper_triage_themes_theme_id_fkey"
            columns: ["theme_id"]
            isOneToOne: false
            referencedRelation: "research_themes"
            referencedColumns: ["id"]
          },
          {
            foreignKeyName: "paper_triage_themes_triage_id_fkey"
            columns: ["triage_id"]
            isOneToOne: false
            referencedRelation: "paper_triage"
            referencedColumns: ["id"]
          },
        ]
      }
      research_themes: {
        Row: {
          created_at: string
          id: string
          name: string
          summary: string | null
          updated_at: string
          user_id: string
        }
        Insert: {
          created_at?: string
          id?: string
          name: string
          summary?: string | null
          updated_at?: string
          user_id: string
        }
        Update: {
          created_at?: string
          id?: string
          name?: string
          summary?: string | null
          updated_at?: string
          user_id?: string
        }
        Relationships: []
      }
    }
    Views: {
      [_ in never]: never
    }
    Functions: {
      [_ in never]: never
    }
    Enums: {
      [_ in never]: never
    }
    CompositeTypes: {
      [_ in never]: never
    }
  }
}

type DefaultSchema = Database[Extract<keyof Database, "public">]

export type Tables<
  DefaultSchemaTableNameOrOptions extends
    | keyof (DefaultSchema["Tables"] & DefaultSchema["Views"])
    | { schema: keyof Database },
  TableName extends DefaultSchemaTableNameOrOptions extends {
    schema: keyof Database
  }
    ? keyof (Database[DefaultSchemaTableNameOrOptions["schema"]]["Tables"] &
        Database[DefaultSchemaTableNameOrOptions["schema"]]["Views"])
    : never = never,
> = DefaultSchemaTableNameOrOptions extends { schema: keyof Database }
  ? (Database[DefaultSchemaTableNameOrOptions["schema"]]["Tables"] &
      Database[DefaultSchemaTableNameOrOptions["schema"]]["Views"])[TableName] extends {
      Row: infer R
    }
    ? R
    : never
  : DefaultSchemaTableNameOrOptions extends keyof (DefaultSchema["Tables"] &
        DefaultSchema["Views"])
    ? (DefaultSchema["Tables"] &
        DefaultSchema["Views"])[DefaultSchemaTableNameOrOptions] extends {
        Row: infer R
      }
      ? R
      : never
    : never

export type TablesInsert<
  DefaultSchemaTableNameOrOptions extends
    | keyof DefaultSchema["Tables"]
    | { schema: keyof Database },
  TableName extends DefaultSchemaTableNameOrOptions extends {
    schema: keyof Database
  }
    ? keyof Database[DefaultSchemaTableNameOrOptions["schema"]]["Tables"]
    : never = never,
> = DefaultSchemaTableNameOrOptions extends { schema: keyof Database }
  ? Database[DefaultSchemaTableNameOrOptions["schema"]]["Tables"][TableName] extends {
      Insert: infer I
    }
    ? I
    : never
  : DefaultSchemaTableNameOrOptions extends keyof DefaultSchema["Tables"]
    ? DefaultSchema["Tables"][DefaultSchemaTableNameOrOptions] extends {
        Insert: infer I
      }
      ? I
      : never
    : never

export type TablesUpdate<
  DefaultSchemaTableNameOrOptions extends
    | keyof DefaultSchema["Tables"]
    | { schema: keyof Database },
  TableName extends DefaultSchemaTableNameOrOptions extends {
    schema: keyof Database
  }
    ? keyof Database[DefaultSchemaTableNameOrOptions["schema"]]["Tables"]
    : never = never,
> = DefaultSchemaTableNameOrOptions extends { schema: keyof Database }
  ? Database[DefaultSchemaTableNameOrOptions["schema"]]["Tables"][TableName] extends {
      Update: infer U
    }
    ? U
    : never
  : DefaultSchemaTableNameOrOptions extends keyof DefaultSchema["Tables"]
    ? DefaultSchema["Tables"][DefaultSchemaTableNameOrOptions] extends {
        Update: infer U
      }
      ? U
      : never
    : never

export type Enums<
  DefaultSchemaEnumNameOrOptions extends
    | keyof DefaultSchema["Enums"]
    | { schema: keyof Database },
  EnumName extends DefaultSchemaEnumNameOrOptions extends {
    schema: keyof Database
  }
    ? keyof Database[DefaultSchemaEnumNameOrOptions["schema"]]["Enums"]
    : never = never,
> = DefaultSchemaEnumNameOrOptions extends { schema: keyof Database }
  ? Database[DefaultSchemaEnumNameOrOptions["schema"]]["Enums"][EnumName]
  : DefaultSchemaEnumNameOrOptions extends keyof DefaultSchema["Enums"]
    ? DefaultSchema["Enums"][DefaultSchemaEnumNameOrOptions]
    : never

export type CompositeTypes<
  PublicCompositeTypeNameOrOptions extends
    | keyof DefaultSchema["CompositeTypes"]
    | { schema: keyof Database },
  CompositeTypeName extends PublicCompositeTypeNameOrOptions extends {
    schema: keyof Database
  }
    ? keyof Database[PublicCompositeTypeNameOrOptions["schema"]]["CompositeTypes"]
    : never = never,
> = PublicCompositeTypeNameOrOptions extends { schema: keyof Database }
  ? Database[PublicCompositeTypeNameOrOptions["schema"]]["CompositeTypes"][CompositeTypeName]
  : PublicCompositeTypeNameOrOptions extends keyof DefaultSchema["CompositeTypes"]
    ? DefaultSchema["CompositeTypes"][PublicCompositeTypeNameOrOptions]
    : never

export const Constants = {
  public: {
    Enums: {},
  },
} as const
