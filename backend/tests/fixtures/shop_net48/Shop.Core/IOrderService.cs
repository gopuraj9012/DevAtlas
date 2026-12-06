namespace Shop.Core
{
    public interface IOrderService
    {
        Order Find(int id);
    }

    public class Order
    {
        public int Id { get; set; }
        public string Customer { get; set; }
        public decimal Total { get; set; }
    }
}
