<%@ Control Language="C#" AutoEventWireup="true" CodeBehind="Cart.ascx.cs" Inherits="Shop.WebForms.Controls.Cart" %>
<span class="cart">
    <asp:HyperLink ID="lnkCart" runat="server" NavigateUrl="~/Cart.aspx">Cart (<asp:Literal ID="litCount" runat="server" />)</asp:HyperLink>
</span>
