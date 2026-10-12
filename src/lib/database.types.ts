
export type Json = string | number | boolean | null | { [key: string]: Json | undefined } | Json[]

export type Database = {
  
  "graphql_public": {
          Tables: {
            [_ in never]: never
          }
          Views: {
            [_ in never]: never
          }
          Functions: {
            "graphql":
{ Args: { "extensions"?: Json,"operationName"?: string,"query"?: string,"variables"?: Json }; Returns: Json
                           }
          }
          Enums: {
            [_ in never]: never
          }
          CompositeTypes: {
            [_ in never]: never
          }
        },"public": {
          Tables: {
            "admins": {
                  Row: {
                    "auth_user_id": string
                  }
                  ComputedFields: never
                  Insert: {
                    "auth_user_id": string
                  }
                  Update: {
                    "auth_user_id"?: string
                  }
                  Relationships: [
                    
                  ]
                },"member_secrets": {
                  Row: {
                    "member_id": string,"secret": string
                  }
                  ComputedFields: never
                  Insert: {
                    "member_id": string,"secret"?: string
                  }
                  Update: {
                    "member_id"?: string,"secret"?: string
                  }
                  Relationships: [
                    {
      foreignKeyName: "member_secrets_member_id_fkey"
      columns: ["member_id"]
isOneToOne: true
      referencedRelation: "members"
      referencedColumns: ["id"]
    }
                  ]
                },"members": {
                  Row: {
                    "auth_user_id": string | null,"created_at": string,"email": string,"expires_at": string | null,"full_name": string,"id": string,"institution": Database["public"]['Enums']["institution"] | null,"institution_other": string | null,"level": Database["public"]['Enums']["member_level"] | null,"major": string | null,"marketing_consent_at": string | null,"member_code": string,"preferred_name": string | null,"renewed_at": string | null,"status": Database["public"]['Enums']["member_status"]
                  }
                  ComputedFields: never
                  Insert: {
                    "auth_user_id"?: string | null,"created_at"?: string,"email": string,"expires_at"?: string | null,"full_name": string,"id"?: string,"institution"?: Database["public"]['Enums']["institution"] | null,"institution_other"?: string | null,"level"?: Database["public"]['Enums']["member_level"] | null,"major"?: string | null,"marketing_consent_at"?: string | null,"member_code"?: string,"preferred_name"?: string | null,"renewed_at"?: string | null,"status"?: Database["public"]['Enums']["member_status"]
                  }
                  Update: {
                    "auth_user_id"?: string | null,"created_at"?: string,"email"?: string,"expires_at"?: string | null,"full_name"?: string,"id"?: string,"institution"?: Database["public"]['Enums']["institution"] | null,"institution_other"?: string | null,"level"?: Database["public"]['Enums']["member_level"] | null,"major"?: string | null,"marketing_consent_at"?: string | null,"member_code"?: string,"preferred_name"?: string | null,"renewed_at"?: string | null,"status"?: Database["public"]['Enums']["member_status"]
                  }
                  Relationships: [
                    
                  ]
                },"membership_requests": {
                  Row: {
                    "created_at": string,"decided_at": string | null,"decided_by": string | null,"email": string,"full_name": string,"id": string,"institution": Database["public"]['Enums']["institution"],"institution_other": string | null,"level": Database["public"]['Enums']["member_level"],"major": string,"member_id": string | null,"renewal": boolean,"status": Database["public"]['Enums']["request_status"]
                  }
                  ComputedFields: never
                  Insert: {
                    "created_at"?: string,"decided_at"?: string | null,"decided_by"?: string | null,"email": string,"full_name": string,"id"?: string,"institution": Database["public"]['Enums']["institution"],"institution_other"?: string | null,"level": Database["public"]['Enums']["member_level"],"major": string,"member_id"?: string | null,"renewal"?: boolean,"status"?: Database["public"]['Enums']["request_status"]
                  }
                  Update: {
                    "created_at"?: string,"decided_at"?: string | null,"decided_by"?: string | null,"email"?: string,"full_name"?: string,"id"?: string,"institution"?: Database["public"]['Enums']["institution"],"institution_other"?: string | null,"level"?: Database["public"]['Enums']["member_level"],"major"?: string,"member_id"?: string | null,"renewal"?: boolean,"status"?: Database["public"]['Enums']["request_status"]
                  }
                  Relationships: [
                    {
      foreignKeyName: "membership_requests_member_id_fkey"
      columns: ["member_id"]
isOneToOne: false
      referencedRelation: "members"
      referencedColumns: ["id"]
    }
                  ]
                },"partners": {
                  Row: {
                    "active": boolean,"category": string | null,"created_at": string,"id": string,"link_fingerprint": string | null,"link_token_hash": string | null,"name": string
                  }
                  ComputedFields: never
                  Insert: {
                    "active"?: boolean,"category"?: string | null,"created_at"?: string,"id"?: string,"link_fingerprint"?: never,"link_token_hash"?: string | null,"name": string
                  }
                  Update: {
                    "active"?: boolean,"category"?: string | null,"created_at"?: string,"id"?: string,"link_fingerprint"?: never,"link_token_hash"?: string | null,"name"?: string
                  }
                  Relationships: [
                    
                  ]
                },"redemptions": {
                  Row: {
                    "bill_amount": number | null,"bill_reported_at": string | null,"created_at": string,"id": string,"link_fingerprint": string | null,"member_id": string | null,"method": Database["public"]['Enums']["redemption_method"],"partner_id": string,"result": Database["public"]['Enums']["redemption_result"],"reward_id": string | null
                  }
                  ComputedFields: never
                  Insert: {
                    "bill_amount"?: number | null,"bill_reported_at"?: string | null,"created_at"?: string,"id"?: string,"link_fingerprint"?: string | null,"member_id"?: string | null,"method": Database["public"]['Enums']["redemption_method"],"partner_id": string,"result": Database["public"]['Enums']["redemption_result"],"reward_id"?: string | null
                  }
                  Update: {
                    "bill_amount"?: number | null,"bill_reported_at"?: string | null,"created_at"?: string,"id"?: string,"link_fingerprint"?: string | null,"member_id"?: string | null,"method"?: Database["public"]['Enums']["redemption_method"],"partner_id"?: string,"result"?: Database["public"]['Enums']["redemption_result"],"reward_id"?: string | null
                  }
                  Relationships: [
                    {
      foreignKeyName: "redemptions_member_id_fkey"
      columns: ["member_id"]
isOneToOne: false
      referencedRelation: "members"
      referencedColumns: ["id"]
    },{
      foreignKeyName: "redemptions_partner_id_fkey"
      columns: ["partner_id"]
isOneToOne: false
      referencedRelation: "partners"
      referencedColumns: ["id"]
    },{
      foreignKeyName: "redemptions_partner_id_fkey"
      columns: ["partner_id"]
isOneToOne: false
      referencedRelation: "v_partner_summary"
      referencedColumns: ["partner_id"]
    },{
      foreignKeyName: "redemptions_reward_id_fkey"
      columns: ["reward_id"]
isOneToOne: false
      referencedRelation: "rewards"
      referencedColumns: ["id"]
    }
                  ]
                },"reward_tiers": {
                  Row: {
                    "discount_percent": number,"min_spend": number,"reward_id": string
                  }
                  ComputedFields: never
                  Insert: {
                    "discount_percent": number,"min_spend"?: number,"reward_id": string
                  }
                  Update: {
                    "discount_percent"?: number,"min_spend"?: number,"reward_id"?: string
                  }
                  Relationships: [
                    {
      foreignKeyName: "reward_tiers_reward_id_fkey"
      columns: ["reward_id"]
isOneToOne: false
      referencedRelation: "rewards"
      referencedColumns: ["id"]
    }
                  ]
                },"rewards": {
                  Row: {
                    "active": boolean,"id": string,"partner_id": string,"terms": (string)[],"title": string,"type": string
                  }
                  ComputedFields: never
                  Insert: {
                    "active"?: boolean,"id"?: string,"partner_id": string,"terms"?: (string)[],"title": string,"type"?: string
                  }
                  Update: {
                    "active"?: boolean,"id"?: string,"partner_id"?: string,"terms"?: (string)[],"title"?: string,"type"?: string
                  }
                  Relationships: [
                    {
      foreignKeyName: "rewards_partner_id_fkey"
      columns: ["partner_id"]
isOneToOne: false
      referencedRelation: "partners"
      referencedColumns: ["id"]
    },{
      foreignKeyName: "rewards_partner_id_fkey"
      columns: ["partner_id"]
isOneToOne: false
      referencedRelation: "v_partner_summary"
      referencedColumns: ["partner_id"]
    }
                  ]
                }
          }
          Views: {
            "v_partner_summary": {
                  Row: {
                    "attempts": number | null,"bills_reported": number | null,"manual": number | null,"mean_bill": number | null,"members": number | null,"partner_id": string | null,"partner_name": string | null,"rejected": number | null,"rejected_expired": number | null,"rejected_inactive": number | null,"rejected_unrecognised": number | null,"reward_title": string | null,"scanned": number | null,"self_reported": number | null
                  }
                  ComputedFields: never
                  Relationships: [
                    
                  ]
                },"v_weekly": {
                  Row: {
                    "manual": number | null,"partner_id": string | null,"scanned": number | null,"self_reported": number | null,"week_start": string | null
                  }
                  ComputedFields: never
                  Relationships: [
                    {
      foreignKeyName: "redemptions_partner_id_fkey"
      columns: ["partner_id"]
isOneToOne: false
      referencedRelation: "partners"
      referencedColumns: ["id"]
    },{
      foreignKeyName: "redemptions_partner_id_fkey"
      columns: ["partner_id"]
isOneToOne: false
      referencedRelation: "v_partner_summary"
      referencedColumns: ["partner_id"]
    }
                  ]
                }
          }
          Functions: {
            "academic_year_end":
{ Args: { "p_now"?: string }; Returns: string
                           },
"complete_setup":
{ Args: Record<PropertyKey, never>; Returns: undefined
                           },
"create_partner_link":
{ Args: { "p_partner_id": string }; Returns: string
                           },
"current_member_id":
{ Args: Record<PropertyKey, never>; Returns: string
                           },
"decline_membership_request":
{ Args: { "p_request_id": string }; Returns: undefined
                           },
"delete_member":
{ Args: { "p_member_id": string }; Returns: string
                           },
"delete_partner":
{ Args: { "p_partner_id": string }; Returns: string
                           },
"delete_redemption":
{ Args: { "p_redemption_id": string }; Returns: undefined
                           },
"delete_self_report":
{ Args: { "p_redemption_id": string }; Returns: undefined
                           },
"generate_member_code":
{ Args: Record<PropertyKey, never>; Returns: string
                           },
"is_admin":
{ Args: Record<PropertyKey, never>; Returns: boolean
                           },
"lookup_member":
{ Args: { "p_member_code": string,"p_partner_token": string }; Returns: Database["public"]['CompositeTypes']["scan_verdict"]
                          SetofOptions: {
        from: "*"
        to: "scan_verdict"
        isOneToOne: true
        isSetofReturn: false
      } },
"report_bill":
{ Args: { "p_amount": number,"p_redemption_id": string }; Returns: undefined
                           },
"request_membership":
{ Args: { "p_email": string,"p_full_name": string,"p_institution": Database["public"]['Enums']["institution"],"p_institution_other": string,"p_level": Database["public"]['Enums']["member_level"],"p_major": string }; Returns: string
                           },
"revoke_partner_link":
{ Args: { "p_partner_id": string }; Returns: undefined
                           },
"save_partner":
{ Args: { "p_category": string,"p_name": string,"p_partner_id": string,"p_terms": (string)[],"p_tiers": Json,"p_title": string }; Returns: string
                           },
"save_setup_details":
{ Args: { "p_full_name": string,"p_institution": Database["public"]['Enums']["institution"],"p_institution_other": string,"p_level": Database["public"]['Enums']["member_level"],"p_major": string,"p_marketing_opt_in": boolean,"p_preferred_name": string }; Returns: undefined
                           },
"scanner_partner":
{ Args: { "p_partner_token": string }; Returns: string
                           },
"self_report":
{ Args: { "p_partner_id": string }; Returns: string
                           },
"sign_code":
{ Args: { "p_member_code": string,"p_secret": string,"p_window": number }; Returns: string
                           },
"undo_self_report":
{ Args: { "p_redemption_id": string }; Returns: undefined
                           },
"verify_scan":
{ Args: { "p_code": string,"p_partner_token": string }; Returns: Database["public"]['CompositeTypes']["scan_verdict"]
                          SetofOptions: {
        from: "*"
        to: "scan_verdict"
        isOneToOne: true
        isSetofReturn: false
      } }
          }
          Enums: {
            "institution": "utsg"|"utm"|"utsc"|"tmu"|"york"|"ocad"|"george_brown"|"humber"|"seneca"|"centennial"|"other","member_level": "undergrad"|"grad"|"alumni","member_status": "invited"|"active"|"inactive","redemption_method": "scan"|"manual"|"self_reported","redemption_result": "valid"|"expired_code"|"inactive_member"|"unrecognised","request_status": "pending"|"approved"|"declined"
          }
          CompositeTypes: {
            "scan_verdict": {
                        "result": Database["public"]['Enums']["redemption_result"] | null,"member_name": string | null,"reward_title": string | null,"repeat": boolean | null
                      }
          }
        }
}

type DatabaseWithoutInternals = Omit<Database, '__InternalSupabase'>

type DefaultSchema = DatabaseWithoutInternals[Extract<keyof Database, "public">]

export type Tables<
  DefaultSchemaTableNameOrOptions extends
    | keyof (DefaultSchema["Tables"] & DefaultSchema["Views"])
    | { schema: keyof DatabaseWithoutInternals },
  TableName extends DefaultSchemaTableNameOrOptions extends {
    schema: keyof DatabaseWithoutInternals
  }
    ? keyof (DatabaseWithoutInternals[DefaultSchemaTableNameOrOptions["schema"]]["Tables"] &
        DatabaseWithoutInternals[DefaultSchemaTableNameOrOptions["schema"]]["Views"])
    : never = never
> = DefaultSchemaTableNameOrOptions extends { schema: keyof DatabaseWithoutInternals }
  ? (DatabaseWithoutInternals[DefaultSchemaTableNameOrOptions["schema"]]["Tables"] &
      DatabaseWithoutInternals[DefaultSchemaTableNameOrOptions["schema"]]["Views"])[TableName] extends {
      Row: infer R
    }
    ? R
    : never
  : DefaultSchemaTableNameOrOptions extends keyof (DefaultSchema["Tables"] & DefaultSchema["Views"])
  ? (DefaultSchema["Tables"] & DefaultSchema["Views"])[DefaultSchemaTableNameOrOptions] extends {
      Row: infer R
    }
    ? R
    : never
  : never

export type TablesInsert<
  DefaultSchemaTableNameOrOptions extends
    | keyof DefaultSchema["Tables"]
    | { schema: keyof DatabaseWithoutInternals },
  TableName extends DefaultSchemaTableNameOrOptions extends {
    schema: keyof DatabaseWithoutInternals
  }
    ? keyof DatabaseWithoutInternals[DefaultSchemaTableNameOrOptions["schema"]]["Tables"]
    : never = never
> = DefaultSchemaTableNameOrOptions extends { schema: keyof DatabaseWithoutInternals }
  ? DatabaseWithoutInternals[DefaultSchemaTableNameOrOptions["schema"]]["Tables"][TableName] extends {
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
    | { schema: keyof DatabaseWithoutInternals },
  TableName extends DefaultSchemaTableNameOrOptions extends {
    schema: keyof DatabaseWithoutInternals
  }
    ? keyof DatabaseWithoutInternals[DefaultSchemaTableNameOrOptions["schema"]]["Tables"]
    : never = never
> = DefaultSchemaTableNameOrOptions extends { schema: keyof DatabaseWithoutInternals }
  ? DatabaseWithoutInternals[DefaultSchemaTableNameOrOptions["schema"]]["Tables"][TableName] extends {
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
    | { schema: keyof DatabaseWithoutInternals },
  EnumName extends DefaultSchemaEnumNameOrOptions extends {
    schema: keyof DatabaseWithoutInternals
  }
    ? keyof DatabaseWithoutInternals[DefaultSchemaEnumNameOrOptions["schema"]]["Enums"]
    : never = never
> = DefaultSchemaEnumNameOrOptions extends { schema: keyof DatabaseWithoutInternals }
  ? DatabaseWithoutInternals[DefaultSchemaEnumNameOrOptions["schema"]]["Enums"][EnumName]
  : DefaultSchemaEnumNameOrOptions extends keyof DefaultSchema["Enums"]
  ? DefaultSchema["Enums"][DefaultSchemaEnumNameOrOptions]
  : never

export type CompositeTypes<
  PublicCompositeTypeNameOrOptions extends
    | keyof DefaultSchema["CompositeTypes"]
    | { schema: keyof DatabaseWithoutInternals },
  CompositeTypeName extends PublicCompositeTypeNameOrOptions extends {
    schema: keyof DatabaseWithoutInternals
  }
    ? keyof DatabaseWithoutInternals[PublicCompositeTypeNameOrOptions["schema"]]["CompositeTypes"]
    : never = never
> = PublicCompositeTypeNameOrOptions extends { schema: keyof DatabaseWithoutInternals }
  ? DatabaseWithoutInternals[PublicCompositeTypeNameOrOptions["schema"]]["CompositeTypes"][CompositeTypeName]
  : PublicCompositeTypeNameOrOptions extends keyof DefaultSchema["CompositeTypes"]
  ? DefaultSchema["CompositeTypes"][PublicCompositeTypeNameOrOptions]
  : never

export const Constants = {
  "graphql_public": {
          Enums: {
            
          }
        },"public": {
          Enums: {
            "institution": ["utsg", "utm", "utsc", "tmu", "york", "ocad", "george_brown", "humber", "seneca", "centennial", "other"],"member_level": ["undergrad", "grad", "alumni"],"member_status": ["invited", "active", "inactive"],"redemption_method": ["scan", "manual", "self_reported"],"redemption_result": ["valid", "expired_code", "inactive_member", "unrecognised"],"request_status": ["pending", "approved", "declined"]
          }
        }
} as const
